"""Fill in the celebrity database of Kiss, Marry, Kill (game/kmk/people).

    pip install opencv-python-headless           # only this tool needs it
    export WIKIMEDIA_CONTACT=...                 # an email or web page: see below
    python -m tools.celebs                       # whoever has no photo yet
    python -m tools.celebs "Bad Bunny" Cher      # get these again
    python -m tools.celebs --sheet sheet.jpg     # a picture of everyone, to look them over

To add someone, put {"name": "Bad Bunny", "field": "Musicians"} in people.json and run it.
Optional in an entry, written by hand:

    "wikipedia"  the title of their English Wikipedia page, if it isn't their name
    "file"       a photo on Wikimedia Commons to use instead of the one Wikidata has
    "say"        how the host says the name ("K S I")
    "aka"        other names players may text (["speed"])

The rest comes from Wikidata and Wikimedia Commons: the photo, cut round the face, and who
took it. Only photos under a free licence are used. Someone who has died, or is under 18
(now, or in the photo), is refused, and so is a photo with no clear face.

Wikimedia's robot policy (https://w.wiki/4wJS) asks every script to say how to reach whoever
runs it, and blocks the ones that don't. WIKIMEDIA_CONTACT is sent to them, and only to them.
"""
from __future__ import annotations

import argparse
import html
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from game.kmk.celebs import FOLDER, file_name, words

LIST, PHOTOS = FOLDER / "people.json", FOLDER / "photos"
SIZE = (480, 600)
FACE = 0.40  # the face's height, as a part of the photo's
FACE_AT = 0.43  # how far down the middle of the face is
SMALLEST_FACE = 90  # pixels, in the photo as downloaded: smaller is blurry
ADULT = 18
AT_ONCE = 2  # downloads at the same time: the most the robot policy allows
FREE = re.compile(r"^(cc0|cc by(-sa)? \d|public domain|pd\b|cc-by|attribution)", re.I)
GENDERS = {"Q6581097": "man", "Q6581072": "woman", "Q2449503": "man", "Q1052281": "woman",
           "Q48270": "nonbinary"}
MODEL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
         "face_detection_yunet/face_detection_yunet_2023mar.onnx")


class Refused(Exception):
    """This person or photo can't be used. Says why."""


def get(client: httpx.Client, url: str, **params) -> httpx.Response:
    for wait in (2, 5, 15, 0):
        response = client.get(url, params=params or None)
        if response.status_code not in (429, 503) or not wait:
            break
        time.sleep(min(30.0, float(response.headers.get("retry-after") or wait)))
    return response.raise_for_status()


def batches(items: list, size: int = 50):
    return (items[i:i + size] for i in range(0, len(items), size))


# ---- who they are ---------------------------------------------------------------


def look_up(client, people: list[dict]) -> dict[str, dict]:
    """name -> their Wikidata claims."""
    found = {}
    for some in batches(people):
        titles = {p.get("wikipedia") or p["name"]: p["name"] for p in some}
        answer = get(client, "https://en.wikipedia.org/w/api.php", action="query", redirects=1,
                     prop="pageprops", ppprop="wikibase_item", titles="|".join(titles),
                     format="json", formatversion=2).json()["query"]
        moved = {m["from"]: m["to"] for m in answer.get("normalized", []) + answer.get("redirects", [])}
        items = {p["title"]: p.get("pageprops", {}).get("wikibase_item") for p in answer["pages"]}
        ids = {}
        for title, name in titles.items():
            while title in moved:
                title = moved[title]
            if items.get(title):
                ids[items[title]] = name
        entities = get(client, "https://www.wikidata.org/w/api.php", action="wbgetentities",
                       ids="|".join(ids), props="claims", format="json").json()["entities"]
        found |= {ids[key]: entity.get("claims", {}) for key, entity in entities.items()}
    return found


def values(claims: dict, key: str) -> list:
    """The values of one Wikidata claim, the preferred ones first."""
    order = sorted(claims.get(key, []), key=lambda c: c["rank"] != "preferred")
    return [c["mainsnak"]["datavalue"]["value"] for c in order if "datavalue" in c["mainsnak"]]


def check_person(claims: dict) -> tuple[str, str, int]:
    """(gender, photo file, year born). Refused if they can't be in the game."""
    if values(claims, "P570"):
        raise Refused("has died")
    if not (born := values(claims, "P569")):
        raise Refused("no date of birth, so no way to check their age")
    year, month, day = (int(n) for n in re.match(r"\+(\d+)-(\d+)-(\d+)", born[0]["time"]).groups())
    today = date.today()
    if today.year - year - ((today.month, today.day) < (month or 12, day or 31)) < ADULT:
        raise Refused("is under 18")
    genders = [GENDERS[g["id"]] for g in values(claims, "P21") if g["id"] in GENDERS]
    return genders[0] if genders else "unknown", next(iter(values(claims, "P18")), ""), year


# ---- their photo ------------------------------------------------------------------


def plain(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def photo_info(client, files: list[str]) -> dict[str, dict]:
    found = {}
    for some in batches(files):
        answer = get(client, "https://commons.wikimedia.org/w/api.php", action="query",
                     titles="|".join(f"File:{f}" for f in some), prop="imageinfo",
                     iiprop="url|size|extmetadata", iiurlwidth=1280, format="json",
                     formatversion=2).json()["query"]
        moved = {m["to"]: m["from"] for m in answer.get("normalized", [])}
        for page in answer["pages"]:
            if page.get("imageinfo"):
                title = moved.get(page["title"], page["title"])
                found[title.removeprefix("File:")] = page["imageinfo"][0]
    return found


def credit(info: dict, born: int) -> dict:
    """Who took it and under which licence. Refused if it isn't free, or they were a minor."""
    meta = {key: plain(str(value["value"])) for key, value in info["extmetadata"].items()}
    licence = meta.get("LicenseShortName", "")
    if not FREE.match(licence):
        raise Refused(f"the photo's licence is {licence or 'unknown'!r}")
    taken = re.search(r"\b(19|20)\d\d\b", meta.get("DateTimeOriginal", ""))
    if taken and int(taken[0]) - born <= ADULT:
        raise Refused(f"the photo is from {taken[0]}, when they were {ADULT} or younger")
    return {"by": (meta.get("Artist") or "Unknown")[:120], "licence": licence,
            "licence_url": meta.get("LicenseUrl", ""), "source": info["descriptionurl"],
            "year": int(taken[0]) if taken else None}


_local = threading.local()


def model_file(client) -> Path:
    path = Path(tempfile.gettempdir()) / "face_detection_yunet_2023mar.onnx"
    if not path.exists():
        path.write_bytes(get(client, MODEL).content)
    return path


def faces(image: Image.Image, model: Path) -> list[tuple[float, float, float, float]]:
    """(x, y, width, height) of every face, the largest first."""
    import cv2

    if not hasattr(_local, "finder"):
        _local.finder = cv2.FaceDetectorYN.create(str(model), "", (320, 320), 0.7)
    small = image.copy()
    small.thumbnail((960, 960))
    _local.finder.setInputSize(small.size)
    _, rows = _local.finder.detect(np.asarray(small)[:, :, ::-1].copy())
    scale = image.width / small.width
    boxes = [tuple(float(v) * scale for v in row[:4]) for row in (rows if rows is not None else [])]
    return sorted(boxes, key=lambda b: -b[2] * b[3])


def cut(image: Image.Image, face) -> Image.Image:
    """An upright picture round the face. A photo that stops short is used up to its edge."""
    x, y, wide, tall = face
    if tall < SMALLEST_FACE:
        raise Refused(f"the face is only {tall:.0f} pixels tall")
    height = min(tall / FACE, image.height, image.width * SIZE[1] / SIZE[0])
    width = height * SIZE[0] / SIZE[1]
    left = min(max(0, x + wide / 2 - width / 2), image.width - width)
    top = min(max(0, y + tall / 2 - height * FACE_AT), image.height - height)
    box = tuple(round(v) for v in (left, top, left + width, top + height))
    return image.crop(box).resize(SIZE, Image.LANCZOS)


def fetch(client, person: dict, info: dict, model: Path) -> list[str]:
    """Save the photo. Returns what is worth a look by eye."""
    data = get(client, info.get("thumburl") or info["url"]).content
    image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    found = faces(image, model)
    if not found:
        raise Refused("no clear face in the photo")
    cut(image, found[0]).save(PHOTOS / file_name(person["name"]), quality=82, optimize=True)
    first, *others = (w * h for _, _, w, h in found)
    return ["several people in the photo"] if others and others[0] > first * 0.4 else []


# ---- everyone -------------------------------------------------------------------------


def save(people: list[dict]) -> None:
    people.sort(key=lambda p: (p["field"], file_name(p["name"])))
    lines = ",\n".join(json.dumps(p, ensure_ascii=False) for p in people)
    LIST.write_text(f"[\n{lines}\n]\n", encoding="utf-8")


def fill_in(people: list[dict], wanted: list[dict]) -> int:
    """Look up and download `wanted`. Returns how many were refused."""
    refused = 0
    agent = f"PartyGamePhotoBot/1.0 ({os.environ['WIKIMEDIA_CONTACT']}) python-httpx/{httpx.__version__}"
    with httpx.Client(headers={"User-Agent": agent}, timeout=30, follow_redirects=True) as client:
        model, claims, ready = model_file(client), look_up(client, wanted), []
        for person in wanted:
            try:
                if person["name"] not in claims:
                    raise Refused("no such page on Wikipedia")
                gender, file, born = check_person(claims[person["name"]])
                file = person.get("file") or file
                if not file:
                    raise Refused("no photo on Wikidata")
                ready.append((person, gender, file.replace("_", " "), born))
            except Refused as why:
                refused += 1
                print(f"no   {person['name']}: {why}")
        infos = photo_info(client, [file for _, _, file, _ in ready])

        def one(item) -> bool:
            person, gender, file, born = item
            try:
                if file not in infos:
                    raise Refused(f"{file} is not on Wikimedia Commons")
                taken = credit(infos[file], born)
                notes = fetch(client, person, infos[file], model)
            except (Refused, httpx.HTTPError, OSError) as why:
                print(f"no   {person['name']}: {why}")
                return False
            title = "".join(words(file))
            if not any(len(w) > 2 and w in title
                       for w in words(person.get("wikipedia") or person["name"])):
                notes.append(f"the file is called {file!r}")
            person.update(gender=gender, born=born, credit=taken)
            print(f"{'look' if notes else 'ok  '} {person['name']}{': ' if notes else ''}{'; '.join(notes)}")
            return True

        with ThreadPoolExecutor(AT_ONCE) as pool:
            refused += list(pool.map(one, ready)).count(False)
    save(people)
    return refused


def sheet(people: list[dict], path: str, across: int = 12) -> None:
    from facetime.look import font

    wide, tall = 150, 188
    rows = -(-len(people) // across)
    image = Image.new("RGB", (across * wide, rows * (tall + 24)), "white")
    draw = ImageDraw.Draw(image)
    for index, person in enumerate(people):
        x, y = index % across * wide, index // across * (tall + 24)
        file = PHOTOS / file_name(person["name"])
        if file.exists():
            image.paste(Image.open(file).resize((wide, tall)), (x, y))
        draw.text((x + wide / 2, y + tall + 11), person["name"], font=font(14), fill="black",
                  anchor="mm")
    image.save(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*")
    parser.add_argument("--sheet")
    options = parser.parse_args()
    people = json.loads(LIST.read_text(encoding="utf-8"))
    if options.sheet:
        return sheet(people, options.sheet)
    if unknown := set(options.names) - {p["name"] for p in people}:
        sys.exit(f"Not in people.json: {', '.join(sorted(unknown))}")
    if not os.environ.get("WIKIMEDIA_CONTACT"):
        sys.exit("Set WIKIMEDIA_CONTACT to an email or web page first: see the top of this file.")
    PHOTOS.mkdir(exist_ok=True)
    wanted = [p for p in people if (p["name"] in options.names if options.names
                                    else "credit" not in p)]
    if wanted and fill_in(people, wanted):
        sys.exit("Some were refused: fix or remove them in people.json.")


if __name__ == "__main__":
    main()
