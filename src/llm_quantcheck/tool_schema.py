"""Optional validation of returned arguments. A task file never needs network access."""
import re
from typing import NamedTuple

from llm_quantcheck.outcome import Stop


# Only fixed labels go to the console and CI. ValidationError.message can contain the whole reply.
PROBLEMS = {
    "schema_required": "required field missing", "schema_type": "wrong argument type",
    "schema_minLength": "text too short", "schema_maxLength": "text too long",
    "schema_minItems": "too few items", "schema_maxItems": "too many items",
    "schema_minimum": "number too small", "schema_maximum": "number too large",
    "schema_enum": "value outside enum", "schema_pattern": "pattern mismatch",
    "schema_additionalProperties": "unexpected field", "schema_invalid": "arguments fail schema",
    "schema_multipleOf": "not a valid multiple",
}


class Compiled(NamedTuple):
    validator: object
    references: dict
    format_annotation: bool

    def branches(self, schema):
        """Collect declarations at this location. The validator enforces which branches can match."""
        pending = list(schema) if isinstance(schema, tuple) else [schema]
        seen = set()
        while pending:
            node = pending.pop()
            if not isinstance(node, dict) or id(node) in seen:
                continue
            seen.add(id(node))
            yield node
            if "$ref" in node:
                pending.append(self.references[node["$ref"]])
            for keyword in ("oneOf", "anyOf", "allOf"):
                pending.extend(node.get(keyword, ()))
            for keyword in ("then", "else"):
                if keyword in node:
                    pending.append(node[keyword])


def fields(branches, name):
    """Declarations for one field, including dictionary keys constrained by an extra schema."""
    for node in branches:
        props = node.get("properties", {})
        matched = name in props
        if matched:
            yield props[name]
        for pattern, schema in node.get("patternProperties", {}).items():
            if re.search(pattern, name):
                yield schema
                matched = True
        if not matched and "additionalProperties" in node and node["additionalProperties"] is not False:
            yield node["additionalProperties"]


def item(branches, index):
    """Draft 7 tuple items and 2020-12 prefix items use different keyword names."""
    for node in branches:
        rest = node.get("items", {})
        prefix = node.get("prefixItems", ())
        if isinstance(rest, list):
            prefix, rest = rest, node.get("additionalItems", {})
        yield prefix[index] if index < len(prefix) else rest


# JSON Schema annotations and vocabulary keywords without their own validator.
METADATA = {"$schema", "$comment", "$id", "title", "description", "examples", "default", "readOnly", "writeOnly",
            "contentEncoding", "contentMediaType"}
DRAFT7_URL = "http://json-schema.org/draft-07/schema"
MODERN_URL = "https://json-schema.org/draft/2020-12/schema"


def _compile(schema, label, dialects, registry):
    dialect = schema.get("$schema", MODERN_URL)
    if not isinstance(dialect, str) or dialect.rstrip("#") not in dialects:
        raise Stop(label + " needs Draft 7 or Draft 2020-12.")
    validator, spec = dialects[dialect.rstrip("#")]
    validator.check_schema(schema)
    old = dialect.rstrip("#") != MODERN_URL
    supported = METADATA.union(validator.VALIDATORS, {"then", "else", "definitions"})
    if not old:
        supported.update({"$defs", "$anchor", "minContains", "maxContains", "deprecated", "contentSchema"})
    root = spec.create_resource(schema)
    resolver = registry.resolver_with_root(root)
    todo, references, visited, annotated = [root], {}, set(), False
    while todo:
        part = todo.pop()
        node = part.contents
        if isinstance(node, bool) or id(node) in visited:
            continue
        visited.add(id(node))
        if node is not schema and ("$id" in node or "$schema" in node):
            raise Stop(label + " uses a nested schema ID or dialect. Inline that schema.")
        if {"nullable", "example", "discriminator"} & node.keys():
            raise Stop(label + " uses an OpenAPI keyword. Give the equivalent JSON Schema instead.")
        if "$dynamicRef" in node or node.keys() - supported:
            raise Stop(label + " has an unknown or unsupported schema keyword. Check spelling and the declared draft.")
        if {"format", "contentEncoding", "contentMediaType", "contentSchema"} & node.keys():
            annotated = True
        if "$ref" in node:
            ref = node["$ref"]
            if not ref.startswith("#"):
                raise Stop(label + " uses an external reference. Only local schema references are supported.")
            if old and node.keys() - METADATA - {"$ref", "definitions"}:
                raise Stop(label + " has constraints beside a Draft 7 reference. Move them into allOf.")
            if ref not in references:
                referenced = resolver.lookup(ref).contents
                validator.check_schema(referenced)
                references[ref] = referenced
                # A local pointer can name a schema outside the usual schema keywords.
                todo.append(spec.create_resource(referenced))
        if old and "dependencies" in node:
            # Mixed draft-07 dependencies can be name lists or schemas, in any order.
            todo.extend(spec.create_resource(v) for v in node["dependencies"].values() if isinstance(v, dict))
            part = spec.create_resource({k: v for k, v in node.items() if k != "dependencies"})
        todo.extend(part.subresources())
    for node in references.values():
        seen = set()
        while isinstance(node, dict) and "$ref" in node:
            if id(node) in seen:
                raise Stop(label + " has a circular argument schema reference.")
            seen.add(id(node))
            node = references[node["$ref"]]
    return Compiled(validator(schema, registry=registry), references, annotated)


def compile_tasks(tasks):
    """Compile before the first model request. Support local references, never fetch others."""
    try:
        from jsonschema import Draft7Validator, Draft202012Validator, validators
        from jsonschema.exceptions import SchemaError
        from referencing import Registry
        from referencing.exceptions import Unresolvable
        from referencing.jsonschema import DRAFT7, DRAFT202012
    except ImportError:
        raise Stop("--validate-schema needs the optional validator. Install it with "
                   "python3 -m pip install 'llm-quantcheck[schema]'.") from None

    from llm_quantcheck.tool_decimal import multiple_of
    registry = Registry()  # Empty, with no retrieval callback.
    modern = validators.extend(Draft202012Validator, {"multipleOf": multiple_of})
    legacy = validators.extend(Draft7Validator, {"multipleOf": multiple_of})
    dialects = {MODERN_URL: (modern, DRAFT202012), DRAFT7_URL: (legacy, DRAFT7),
                DRAFT7_URL.replace("http:", "https:"): (legacy, DRAFT7)}
    result = {}
    for number, task in enumerate(tasks, 1):
        checks = result[task["id"]] = {}
        for index, item in enumerate(task["tools"], 1):
            label = "--validate-schema: task %d, tool %d" % (number, index)
            function = item["function"]
            name = function["name"]
            if name in checks:
                raise Stop(label + " has a duplicate function name.")
            if "parameters" not in function:
                raise Stop(label + " needs a parameters schema. Use an empty object schema for a no-argument tool.")
            try:
                checks[name] = _compile(function["parameters"], label, dialects, registry)
            except (SchemaError, ValueError, TypeError, IndexError, AttributeError, RecursionError, re.error, OverflowError):
                raise Stop(label + " has an invalid argument schema. Check constraints and regular expressions.") from None
            except (Unresolvable, KeyError):
                raise Stop(label + " has an unresolved local reference.") from None
    return result


def check(compiled, arguments):
    """Report schema mismatches as task failures. Invalid tests have no verdict."""
    from referencing.exceptions import Unresolvable

    try:
        error = next(compiled.validator.iter_errors(arguments), None)
    except (Unresolvable, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError, re.error):
        raise Stop("--validate-schema: could not evaluate an argument schema. Check its constraints and references.") from None
    if error is not None:
        code = "schema_" + str(error.validator)
        return (code if code in PROBLEMS else "schema_invalid"), None
