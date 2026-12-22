#!/usr/bin/env python3
"""E2E black-box suite — the note-sync workflow (NT-01..NT-10).

Follows what a sync client such as Yanki does: add notes, creating missing
models and decks when the error says so, read the notes back, update or
convert them, attach media, and delete decks. Every case's criteria are
inlined as a "# Spec:" comment under its banner.

Fixture (via API): created by the cases themselves, in decks NT_A and NTxA.

Run:  python3 e2e/suite_notes.py http://localhost:18763
"""

from __future__ import annotations

import base64
import sys
from typing import Any

from anki_client import Client, check, die, summary

MISSING = 999999999999

C = Client("http://localhost:18763")  # replaced in main()


def note(deck: str, front: str, model: str = "NT Basic", **extra: Any) -> dict[str, Any]:
    fields = {"Front": front, "Back": "back"}
    return {"deckName": deck, "modelName": model, "fields": fields, **extra}


def expect_err(case: str, action: str, params: dict[str, Any], expected: str) -> None:
    """Assert the C3 error envelope with exactly the expected message."""
    message = C.err(action, params)
    check(case, message == expected, f"{action} -> {message!r}, expected {expected!r}")


def info(nid: int) -> dict[str, Any]:
    return C.ok("notesInfo", {"notes": [nid]})[0]


def main() -> int:
    global C
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:18763"
    C = Client(base)
    if not C.wait_healthy(tries=30):
        die("server never became healthy")

    # NT-01 addNote error messages
    # Spec: NT-01 — addNote with a missing model, then a missing deck → upstream's exact
    #       messages, which clients match on to create them; no deck is created implicitly.
    expect_err("NT-01", "addNote", {"note": note("NT_A", "x")}, "model was not found: NT Basic")
    template = {"Front": "{{Front}}", "Back": "{{Back}}"}
    model = {
        "modelName": "NT Basic",
        "inOrderFields": ["Front", "Back"],
        "cardTemplates": [template, {"Front": "{{Back}}", "Back": "{{Front}}"}],
    }
    C.ok("createModel", model)
    expect_err("NT-01", "addNote", {"note": note("NT_A", "x")}, "deck was not found: NT_A")
    check("NT-01", "NT_A" not in C.ok("deckNames"), "addNote must not create the deck")
    C.create_deck("NT_A")
    C.create_deck("NTxA")

    # NT-02 createModel duplicate and cloze
    # Spec: NT-02 — createModel for an existing name → "Model name already exists"; isCloze:true
    #       → a note with c1 and c2 gets two cards.
    expect_err("NT-02", "createModel", model, "Model name already exists")
    cloze = {"Front": "{{cloze:Text}}", "Back": "{{cloze:Text}}"}
    C.ok(
        "createModel",
        {
            "modelName": "NT Cloze",
            "inOrderFields": ["Text"],
            "cardTemplates": [cloze],
            "isCloze": True,
        },
    )
    cloze_note = {
        "deckName": "NTxA",
        "modelName": "NT Cloze",
        "fields": {"Text": "{{c1::a}} {{c2::b}}"},
    }
    cloze_id = C.ok("addNote", {"note": cloze_note})
    check("NT-02", len(info(cloze_id)["cards"]) == 2, f"cloze note: {info(cloze_id)!r}")

    # NT-03 notesInfo shape
    # Spec: NT-03 — notesInfo {notes:[n1, MISSING]} → [record, {}]; the record has cards equal to
    #       findCards nid:n1; notesInfo {query} → the same record.
    n1 = C.ok("addNote", {"note": note("NT_A", "nt-one", tags=["keep"])})
    result = C.ok("notesInfo", {"notes": [n1, MISSING]})
    check("NT-03", len(result) == 2 and result[1] == {}, f"missing note -> {result!r}")
    cards = C.find_cards(f"nid:{n1}")
    check("NT-03", len(cards) == 2 and result[0].get("cards") == cards, f"cards: {result[0]!r}")
    queried = C.ok("notesInfo", {"query": f"nid:{n1}"})
    check("NT-03", queried == result[:1], f"query -> {queried!r}")

    # NT-04 duplicates
    # Spec: NT-04 — addNote with an existing first field → duplicate error; with
    #       options.allowDuplicate → a note id.
    duplicate = "cannot create note because it is a duplicate"
    expect_err("NT-04", "addNote", {"note": note("NT_A", "nt-one")}, duplicate)
    allowed = note("NT_A", "nt-one", options={"allowDuplicate": True})
    n2 = C.ok("addNote", {"note": allowed})
    check("NT-04", isinstance(n2, int) and n2 != n1, f"allowDuplicate -> {n2!r}")

    # NT-05 addNotes atomicity
    # Spec: NT-05 — addNotes with one bad note → error; none of the good notes is added.
    message = C.err("addNotes", {"notes": [note("NT_A", "nt-batch"), note("NT_A", "")]})
    check("NT-05", "it is empty" in message, f"addNotes -> {message!r}")
    check("NT-05", C.ok("findNotes", {"query": "nt-batch"}) == [], "nothing added")

    # NT-06 updateNote tags
    # Spec: NT-06 — updateNote without tags keeps them; tags:[] clears them.
    C.ok("updateNote", {"note": {"id": n1, "fields": {"Back": "changed"}}})
    check("NT-06", info(n1)["tags"] == ["keep"], f"omitted tags -> {info(n1)['tags']!r}")
    C.ok("updateNote", {"note": {"id": n1, "tags": []}})
    check("NT-06", info(n1)["tags"] == [], f"empty tags -> {info(n1)['tags']!r}")

    # NT-07 updateNoteModel
    # Spec: NT-07 — a scheduled two-card note converted to a cloze model → same note id, first
    #       card kept with its interval; an unknown model → "Model '...' not found".
    C.ok("setDueDate", {"cards": cards, "days": "7!"})
    converted = {"id": n1, "modelName": "NT Cloze", "fields": {"Text": "{{c1::a}} {{c2::b}}"}}
    C.ok("updateNoteModel", {"note": converted})
    after = info(n1)
    check("NT-07", after["modelName"] == "NT Cloze" and after["cards"] == cards, f"{after!r}")
    intervals = [card["interval"] for card in C.cards_info(cards)]
    check("NT-07", intervals == [7, 7], f"intervals -> {intervals!r}")
    unknown = {**converted, "modelName": "NT Nope"}
    expect_err("NT-07", "updateNoteModel", {"note": unknown}, "Model 'NT Nope' not found")

    # NT-08 media
    # Spec: NT-08 — storeMediaFile with deleteExisting:true → the filename, contents replaced;
    #       retrieveMediaFile for a missing file → false.
    for text in ("one", "two"):
        data = base64.b64encode(text.encode()).decode()
        params = {"filename": "nt.txt", "data": data, "deleteExisting": True}
        stored = C.ok("storeMediaFile", params)
        check("NT-08", stored == "nt.txt", f"storeMediaFile -> {stored!r}")
        content = C.ok("retrieveMediaFile", {"filename": "nt.txt"})
        check("NT-08", content == data, f"retrieveMediaFile -> {content!r}")
    absent = C.ok("retrieveMediaFile", {"filename": "nt-missing.txt"})
    check("NT-08", absent is False, f"missing file -> {absent!r}")

    # NT-09 deleteDecks
    # Spec: NT-09 — deleteDecks without cardsToo → error, deck kept; deleteDecks ["NT_A"] with
    #       cardsToo → its notes are gone and those of NTxA are not ("_" is no wildcard).
    C.err("deleteDecks", {"decks": ["NT_A"]})
    check("NT-09", "NT_A" in C.ok("deckNames"), "deck kept without cardsToo")
    C.ok("deleteDecks", {"decks": ["NT_A"], "cardsToo": True})
    remaining = C.ok("notesInfo", {"notes": [n1, n2, cloze_id]})
    check("NT-09", remaining[:2] == [{}, {}], f"NT_A notes -> {remaining[:2]!r}")
    check("NT-09", remaining[2] != {}, "NTxA note survives")

    # NT-10 guiCheckDatabase
    # Spec: NT-10 — guiCheckDatabase → true; the server stays healthy.
    check("NT-10", C.ok("guiCheckDatabase") is True, "guiCheckDatabase -> true")
    status, _ = C.get("/health")
    check("NT-10", status == 200, f"GET /health status={status}")

    return summary()


if __name__ == "__main__":
    sys.exit(main())
