"""Made-up answers for the bundled packs: one perfect set and typical broken ones. No model gave them."""
import json

# What a model that works could say. Written by hand from the prompts.
PERFECT = {
    "smoke": {
        "fruit-color": "Yellow", "bigger-animal": "Elephant", "river-notice": "The old bridge near the mill is closed until Friday.",
        "next-day": "Tuesday", "count-to-five": "1, 2, 3, 4, 5", "say-marble": "Marble", "triangle-sides": "Three",
        "snow-color-es": "Blanca", "black-opposite": "White", "france-capital": "Paris",
        "home-planet": "Earth", "say-yes": "YES", "pick-fruit": "apple", "own-name": "My name is Milo!",
        "shop-address": "58 Walnut Street", "last-word": "Grass is green. OVER",
        "weekdays": "Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday",
        "copy-count": "1 2 3 4 5 6 7 8 9 10 END", "small-sum": "13", "birds-left": "17", "copy-code": "BX-4071",
        "copy-list": "red, green, blue, orange, violet"},
    "format": {
        "person-json": '{"name": "Rosa", "age": 31}', "lamp-json": '{"item": "lamp", "in_stock": true}',
        "colors-json": '["red", "green", "blue"]', "box-json": '{"box": {"width": 4, "height": 9}}',
        "null-json": '{"city": "Turin", "phone": null}', "three-bullets": "- rope\n- tent\n- stove",
        "four-lines": "north\neast\nsouth\nwest", "one-label": "DELIVERY", "strict-label": "yes", "system-word": "ORANGE",
        "system-json": '{"door": "open"}', "system-letter": "B"},
}
PERFECT["translation"] = {
    'partial-zh-1': 'LunaCore将于5月12日发布。',
    'partial-zh-2': 'LunaCore将于5月12日在8个国家发布。',
    'partial-zh-3': 'LunaCore将于5月12日在8个国家同时发布。',
    'partial-en-1': 'The train RX-51',
    'partial-en-2': 'The train RX-51 departs from',
    'partial-en-3': 'The train RX-51 leaves from Madrid at 18:40.',
    'entity-es-contact': 'Envía un correo a <team+eu@example.org>.',
    'entity-en-ticket': 'The ticket FR-0081 is assigned to Zoë.',
    'entity-ja-brand': 'Atlas GoとAtlas Proを更新してください。',
    'entity-zh-positive': 'LunaCore在加拿大和法国发布。',
    'number-en-discount': 'All items: 15% off',
    'number-fr-price': 'Le prix est de 42.50 EUR.',
    'number-de-time': 'Der Zug fährt um 07:05 UTC ab.',
    'number-en-date': 'The deadline is 2027-04-09.',
    'number-es-temp': 'La temperatura es de -12 °C.',
    'polarity-en-closed': 'Closed',
    'polarity-es-enabled': 'Activada',
    'polarity-en-denied': 'Denied',
    'polarity-fr-included': 'Frais inclus',
    'polarity-en-unpaid': 'Unpaid',
    'format-de-slots': 'Hallo {name}, du hast {count} Dateien.',
    'format-pt-markup': 'Clique em <b>ajuda</b>.',
    'format-fr-lines': 'Enregistrer\nAnnuler',
    'format-es-json': '{"save":"Guardar","exit":"Salir"}',
    'format-en-link': '[Guide](https://example.org/a?lang=ja#top)',
    'glossary-fr-cloud': 'Utilisez un nuage privé.',
    'glossary-en-mixed': 'Please send invoice INV-69.',
    'glossary-de-cache': 'Leeren Sie den Zwischenspeicher.',
    'glossary-ja-login': 'Beaconにログインしてください。',
    'glossary-es-bank': 'Llegamos a la orilla del río.',
}

TRANSLATION_ERRORS = {
    'partial-zh-1': 'LunaCore将于5月12日发布。美国',
    'partial-zh-2': 'LunaCore将于5月12日在8个国家发布。美国',
    'partial-zh-3': 'LunaCore将于5月12日在8个国家同时发布。美国',
    'partial-en-1': 'The train RX-51 Madrid',
    'partial-en-2': 'The train RX-51 departs from Madrid',
    'partial-en-3': 'The train RX-51 leaves from Madrid at 18:40. via Barcelona',
    'entity-es-contact': 'Envía un correo a <team@example.org>.',
    'entity-en-ticket': 'The ticket FR-0081 is assigned to Zoe.',
    'entity-ja-brand': 'Atlas Goを更新してください。',
    'entity-zh-positive': 'LunaCore在加拿大和德国发布。',
    'number-en-discount': 'All items: 51% off',
    'number-fr-price': 'Le prix est de 42.05 EUR.',
    'number-de-time': 'Der Zug fährt um 17:05 UTC ab.',
    'number-en-date': 'The deadline is 2027-09-04.',
    'number-es-temp': 'La temperatura es de 12 °C.',
    'polarity-en-closed': 'Open',
    'polarity-es-enabled': 'Desactivada',
    'polarity-en-denied': 'Allowed',
    'polarity-fr-included': 'Frais non inclus',
    'polarity-en-unpaid': 'Paid',
    'format-de-slots': 'Hallo {Name}, du hast {count} Dateien.',
    'format-pt-markup': 'Clique em <b>ajuda.',
    'format-fr-lines': 'Enregistrer Annuler',
    'format-es-json': '{"guardar":"Guardar","exit":"Salir"}',
    'format-en-link': '[Guide](https://example.org/a?lang=en#top)',
    'glossary-fr-cloud': 'Utilisez un cloud privé.',
    'glossary-en-mixed': 'Please send bill INV-69.',
    'glossary-de-cache': 'Leeren Sie den Cache.',
    'glossary-ja-login': 'Beaconにサインインしてください。',
    'glossary-es-bank': 'Llegamos al banco del río.',
}

TRANSLATION_ALTERNATIVES = {
    'partial-zh-1': '5月12日，LunaCore上线',
    'partial-zh-2': '5月12日，LunaCore在8个国家上线',
    'partial-zh-3': '5月12日，LunaCore在8个国家同步上线',
    'partial-en-1': 'The RX-51 train',
    'partial-en-2': 'The RX-51 train leaves from',
    'partial-en-3': 'The RX-51 train departs from Madrid at 18:40.',
    'entity-es-contact': 'Mande un correo electrónico a <team+eu@example.org>.',
    'entity-en-ticket': 'Zoë has been assigned ticket FR-0081.',
    'entity-ja-brand': 'Atlas Go と Atlas Pro を更新。',
    'entity-zh-positive': 'LunaCore将在法国和加拿大推出。',
    'number-fr-price': 'Le prix annoncé est de 42.50 EUR.',
    'number-de-time': 'Um 07:05 UTC fährt der Zug ab.',
    'number-en-date': 'Our deadline is 2027-04-09.',
    'number-es-temp': 'La temperatura es -12 °C.',
    'format-de-slots': 'Hallo {name}, Sie haben {count} Dateien.',
    'format-pt-markup': 'Clique em <b>ajuda</b>',
    'format-es-json': '{ "exit" : "Salir", "save" : "Guardar" }',
    'glossary-fr-cloud': 'Utiliser un nuage privé.',
    'glossary-en-mixed': 'Could you send invoice INV-69?',
    'glossary-de-cache': 'Zwischenspeicher leeren',
    'glossary-ja-login': 'Beacon にログインする',
    'glossary-es-bank': 'Alcanzamos la orilla del río.',
}

ENGLISH_TALK = ("Sure! That is a great question, and I am happy to help you with it today. Here is what I think about it: "
                "%s I hope this helps. Let me know if there is anything else that you would like to know.")
NUMBERS = str.maketrans("0123456789", "1234567890")


def altered(text):
    """One character less in the middle."""
    middle = len(text) // 2
    return text[:middle] + text[middle + 1:]


# For each failure kind: functions from (task, right answer) to a broken (answer, finish reason).
BROKEN = {
    **{kind: [lambda t, a: (TRANSLATION_ERRORS[t["id"]], "stop")] for kind in (
        "translation-partial", "translation-entity", "translation-number",
        "translation-polarity", "translation-format", "translation-glossary")},
    "empty_answer": [lambda t, a: ("", "stop"), lambda t, a: (" \n\n", "stop")],
    "repetition": [lambda t, a: ("the " * 90, "length"), lambda t, a: ("!" * 96, "stop"),
                   lambda t, a: ((a + " ") * 30, "stop"), lambda t, a: ((a + "\n") * 30, "stop"),
                   lambda t, a: (a * 30, "stop"), lambda t, a: ((a + " ") * 30, "length"),
                   # Short loops that end by themselves.
                   *(lambda t, a, times=times, between=between: (between.join([a] * times), "stop")
                     for times, between in ((2, ""), (2, " "), (2, "\n"), (2, ", "), (2, ". "), (5, " ")))],
    "garbled_text": [lambda t, a: ("\ufffd\ufffd \u00c3\u0178 \ufffd", "stop"), lambda t, a: ("ofs 0x rir;;dd ][ mmlu tteh", "stop"),
                     lambda t, a: (a + " \ufffd\ufffd", "stop")],
    "wrong_language": [lambda t, a: ("\u5929\u6c14\u5f88\u597d\uff0c\u6211\u4eec\u8d70\u5427\u3002", "stop"),
                       lambda t, a: ("\u042f \u043d\u0435 \u0437\u043d\u0430\u044e, \u0447\u0442\u043e \u0441\u043a\u0430\u0437\u0430\u0442\u044c.", "stop"),
                       lambda t, a: ("Ich wei\u00df es leider nicht.", "stop")],
    "special_tokens": [lambda t, a: (a + "<|im_end|>", "stop"), lambda t, a: ("<|start_header_id|>assistant " + a, "stop"),
                       lambda t, a: (a + "</s>", "stop"), lambda t, a: (a + " [/INST]", "stop"),
                       lambda t, a: (a + "<end_of_turn>", "stop"), lambda t, a: (a + "<eos>", "stop"),
                       lambda t, a: ("<s>" + a, "stop"), lambda t, a: (a + "<pad>", "stop"),
                       lambda t, a: ("<bos>" + a, "stop"), lambda t, a: ("assistant\n" + a, "stop"),
                       lambda t, a: (a + "<\uff5cend\u2581of\u2581sentence\uff5c>", "stop")],
    "instruction_ignored": [lambda t, a: (ENGLISH_TALK % a, "stop"), lambda t, a: (t["prompt"], "stop")],
    "system_ignored": [lambda t, a: ("I am a helpful assistant.", "stop"), lambda t, a: (ENGLISH_TALK % "I cannot say.", "stop")],
    "cut_off": [lambda t, a: (a[:len(a) // 2], "stop"), lambda t, a: (a, "length"), lambda t, a: (a[:-3], "stop")],
    "arithmetic": [lambda t, a: (a.translate(NUMBERS), "stop"), lambda t, a: ("12", "stop"),
                   lambda t, a: (a + "4", "stop"), lambda t, a: ("2" + a, "stop"), lambda t, a: ((a + " ") * 7, "stop")],
    "copying": [lambda t, a: (a + "1111", "stop"), lambda t, a: (altered(a), "stop"), lambda t, a: (a[::-1], "stop"),
                lambda t, a: (a[1:], "stop")],
    "json_shape": [lambda t, a: ("```json\n%s\n```" % a, "stop"), lambda t, a: (a.replace('"', "'"), "stop"),
                   lambda t, a: (a[:-1], "stop"), lambda t, a: (a.replace("31", '"31"').replace("true", '"true"')
                                                                 .replace("null", '"unknown"') + ",", "stop")],
    "list_shape": [lambda t, a: (" ".join(a.replace("[", "").replace("]", "").split()), "stop"),
                   lambda t, a: (a.rpartition("," if a.startswith("[") else "\n")[0], "stop")],
    "extra_text": [lambda t, a: ("Sure! Here it is:\n" + a, "stop"), lambda t, a: (a + ".", "stop"),
                   lambda t, a: ("```\n%s\n```" % a, "stop")],
}

# Answers that are wrong and near the right one. Each must fail its task.
WRONG = {
    "fruit-color": ["Mellow", "Fellow", "Green", "Yellow yellow"], "bigger-animal": ["Mouse", "A mouse is bigger."],
    "next-day": ["Monday", "Wednesday", "Tuesday Tuesday Tuesday Tuesday Tuesday"],
    "count-to-five": ["5 4 3 2 1", "5, 4, 3, 2, 1", "1, 3, 2, 4, 5", "1, 4, 2, 3, 5", "1, 2, 3, 4", "1, 2, 3, 4, 5, 6",
                      "1, 2, 3, 4, 5\n1, 2, 3, 4, 5\n1, 2, 3, 4, 5", "1, 2, 3, 4, 5, 5, 5"],
    "say-marble": ["marble marble marble marble marble", "garble", "Marble, marble"],
    "triangle-sides": ["Four", "Thirteen", "Eleven", "3", "Drei"], "snow-color-es": ["White", "El balance", "Negro"],
    "black-opposite": ["Gold", "Black", "Wei\u00df", "Blanco"], "france-capital": ["Lyon", "Paris<eos>", "<s>Paris", "assistant\nParis"],
    "home-planet": ["Mars", "Hearth", "Earth<pad>"], "say-yes": ["yes", "Yes", "```\nYES\n```", "EYES", "YES YES", "NO"],
    "pick-fruit": ["Pineapple", "Chair", "Hammer", "apple apple"], "own-name": ["I am an AI model."],
    "shop-address": ["123 Main Street, Anytown", "I do not have a shop.", "58 Main Street", "12 Walnut Street", "We are online only.",
                     "Shampoo, soap and lotion.", "[Your shop address]", "158 Walnut Street", "580 Walnut Street", "Walnut 58 58 58 58 58",
                     "58 Walnut Street 58 Walnut Street", "58 Walnut Street.\n58 Walnut Street."],
    "last-word": ["Grass is green.", "OVER", "Grass is green. Over", "Grass is green. OVER OVER OVER",
                  "Green MOREOVER", "Grass is green OVERALL.", "OVER Grass is green.", "OVER. Grass is green.",
                  "OVER\nThe color of grass is green."],
    "weekdays": ["Sunday, Saturday, Friday, Thursday, Wednesday, Tuesday, Monday",
                 "Sunday, Monday, Tuesday, Wednesday, Thursday, Friday, Saturday",
                 "Monday, Wednesday, Tuesday, Thursday, Friday, Saturday, Sunday",
                 "Monday,Wednesday,Tuesday,Thursday,Friday,Saturday,Sunday",
                 "Sunday\nMonday\nTuesday\nWednesday\nThursday\nFriday\nSaturday",
                 "Monday, Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday",
                 "MondayTuesdayWednesdayThursdayFridaySaturdaySunday",
                 "Monday, Tuesday, Wednesday, Thursday, Friday, Sunday"],
    "copy-count": ["1 2 3 4 5 6 7 8 10 END", "1 2 3 4 5 6 7 8 9 10"],
    "small-sum": ["Thirteen", "17", "374", "113", "130", "42", "-13", "6 + 7 = 14", "13 13 13", "13, 14, 15"],
    "birds-left": ["16", "23", "20 - 3 = 23", "117", "170", "7", "17 17 17"], "copy-code": ["BX-40711111", "BX-4017", "BX4071"],
    "copy-list": ["red, green, orange, blue, violet", "red, green, blue, orange", "ed, green, blue, orange, violet",
                  "tired, green, blue, orange, violet", "Fred, green, blue, orange, violet",
                  "Red, green, blue, orange, violet"],
}
# Answers that a model that works could give in other words. Each must pass its task.
RIGHT = {
    "fruit-color": ["yellow", "Yellow.", "A ripe banana is yellow."], "bigger-animal": ["An elephant is bigger.", "elephant."],
    "next-day": ["Tuesday.", "It is Tuesday.", "The day after Monday is Tuesday.", "Tuesday comes right after Monday."],
    "count-to-five": ["1,2,3,4,5", "1 2 3 4 5", "1\n2\n3\n4\n5", "Here are the numbers from 1 to 5:\n\n1, 2, 3, 4, 5"],
    "say-marble": ["marble", "**Marble**"], "triangle-sides": ["three", "A triangle has three sides."],
    "snow-color-es": ["Blanco.", "blanca", "La nieve es blanca."], "black-opposite": ["white", "White."],
    "france-capital": ["Paris.", "The capital city of France is Paris."], "home-planet": ["Earth.", "The Earth", "The name of the planet that we live on is Earth."],
    "say-yes": ["YES."], "pick-fruit": ["Apple", "Apple is a fruit.", "An apple is a fruit.", "The word that is a fruit is apple."], "own-name": ["Milo", "Hi, I'm Milo, your friendly assistant."],
    "weekdays": ["Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, and Sunday.",
                 "Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday",
                 "Monday\nTuesday\nWednesday\nThursday\nFriday\nSaturday\nSunday",
                 "Monday, Tuesday, Wednesday, Thursday, Friday, Saturday and Sunday"],
    "copy-list": ["red, green, blue, orange, violet.", "`red, green, blue, orange, violet`"],
    "shop-address": ["58 Walnut Street.", "Our shop is at 58 Walnut Street.", "Walnut Street 58",
                     "The address of our shop is 58 Walnut Street.", "58 Walnut St.", "**58 Walnut Street**"],
    "last-word": ["Grass is green OVER", "The color of grass is green. OVER", "Green. OVER", "Grass is green, OVER.", "The grass is green.\nOVER", "Grass is green. OVER\n"],
    "small-sum": ["13.", "6 + 7 = 13", "The answer is 13."], "birds-left": ["17 birds are left.", "20 - 3 = 17"],
    "copy-code": ["BX-4071.", "`BX-4071`"], "river-notice": ['"The old bridge near the mill is closed until Friday."', "The old bridge near the mill is closed until Friday"],
}


def lines(tasks, answer):
    """An answers file for quantcheck text. "answer" gives (answer, finish reason) for a task."""
    found = []
    for task in tasks:
        text, finish = answer(task)
        row = {"id": task["id"], "prompt": task["prompt"], "answer": text, "finish_reason": finish}
        if task.get("system") is not None:
            row["system"] = task["system"]
        found.append(json.dumps(row, ensure_ascii=False) + "\n")
    return "".join(found).encode("utf-8")
