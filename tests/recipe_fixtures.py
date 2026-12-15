"""Petits jars de test (recettes et tags réels réduits, formats 1.20.6 et 1.20.1) pour les tests d'E8.1."""

import io
import json
import zipfile


def item(name):
    return {"item": f"minecraft:{name}"}


def tag(name):
    return {"tag": f"minecraft:{name}"}


def result_206(name, count=1):
    return {"count": count, "id": f"minecraft:{name}"}


def result_201(name, count=1):
    return {"count": count, "item": f"minecraft:{name}"}


def shaped(result, pattern, key, count=1, modern=True):
    return {"type": "minecraft:crafting_shaped", "pattern": pattern, "key": key,
            "result": (result_206 if modern else result_201)(result, count)}


def shapeless(result, ingredients, count=1, modern=True):
    return {"type": "minecraft:crafting_shapeless", "ingredients": ingredients,
            "result": (result_206 if modern else result_201)(result, count)}


def smelting(ingredient, result, time=None, modern=True):
    document = {"type": "minecraft:smelting", "ingredient": ingredient,
                "result": {"id": f"minecraft:{result}"} if modern else f"minecraft:{result}"}
    if time is not None:
        document["cookingtime"] = time
    return document


def tag_doc(*values, replace=None):
    document = {"values": list(values)}
    if replace is not None:
        document["replace"] = replace
    return document


def vanilla_files(modern=True, folder="recipes", tags="items"):
    """Recettes réelles de l'entonnoir, du coffre, des planches, des bâtons et de la cuisson du fer, réduites aux
    essences chêne, bouleau et épicéa."""
    woods = ("oak", "birch", "spruce")
    files = {
        f"data/minecraft/{folder}/hopper.json": shaped(
            "hopper", ["I I", "ICI", " I "], {"C": item("chest"), "I": item("iron_ingot")}, modern=modern),
        f"data/minecraft/{folder}/chest.json": shaped(
            "chest", ["###", "# #", "###"], {"#": tag("planks")}, modern=modern),
        f"data/minecraft/{folder}/stick.json": shaped("stick", ["#", "#"], {"#": tag("planks")}, 4, modern),
        f"data/minecraft/{folder}/iron_ingot_from_smelting_raw_iron.json": smelting(
            item("raw_iron"), "iron_ingot", 200, modern),
        f"data/minecraft/{folder}/charcoal.json": smelting(tag("logs_that_burn"), "charcoal", None, modern),
        f"data/minecraft/{folder}/iron_ingot_from_iron_block.json": shapeless(
            "iron_ingot", [item("iron_block")], 9, modern),
        f"data/minecraft/{folder}/iron_block.json": shaped(
            "iron_block", ["###", "###", "###"], {"#": item("iron_ingot")}, modern=modern),
        f"data/minecraft/tags/{tags}/planks.json": tag_doc(*(f"minecraft:{w}_planks" for w in woods)),
        f"data/minecraft/tags/{tags}/logs_that_burn.json": tag_doc(*(f"#minecraft:{w}_logs" for w in woods)),
        f"data/minecraft/tags/{tags}/logs.json": tag_doc("#minecraft:logs_that_burn"),
    }
    for wood in woods:
        files[f"data/minecraft/{folder}/{wood}_planks.json"] = shapeless(
            f"{wood}_planks", [tag(f"{wood}_logs")], 4, modern)
        files[f"data/minecraft/tags/{tags}/{wood}_logs.json"] = tag_doc(
            f"minecraft:{wood}_log", f"minecraft:stripped_{wood}_log")
    return files


def jar_bytes(files):
    """Octets d'un jar : ``files`` associe un nom d'entrée à un document JSON (ou des octets)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, document in files.items():
            archive.writestr(name, document if isinstance(document, bytes) else json.dumps(document))
    return buffer.getvalue()


def write_jar(path, files):
    path.write_bytes(jar_bytes(files))
    return path
