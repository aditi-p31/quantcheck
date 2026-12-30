"""Decimal steps for JSON Schema numeric tool parameters."""
from decimal import Decimal
from fractions import Fraction


def _fraction(number):
    # Integers stay exact even beyond the range of a float. For a parsed float,
    # use its decimal spelling rather than the binary approximation of a price.
    return Fraction(number) if isinstance(number, int) else Fraction(Decimal(str(number)))


def multiple_of(validator, divisor, value, schema):
    """JSON Schema multipleOf, without float division or a rounding tolerance."""
    if not validator.is_type(value, "number"):
        return
    try:
        if (_fraction(value) / _fraction(divisor)).denominator == 1:
            return
    except (ArithmeticError, ValueError):
        # An unusable numeric argument fails this call, not the whole comparison.
        pass
    from jsonschema.exceptions import ValidationError

    yield ValidationError("number is not a multiple of the required step")
