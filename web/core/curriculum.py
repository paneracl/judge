"""The classes and book chapters a task can be filed under.

From the textbooks of the Cyprus Ministry of Education, as listed at
https://plirom.schools.ac.cy/el/yliko/didaktiko-yliko (read on 1 January 2027).
Only chapters a program can be written for are here: not hardware, databases,
App Inventor or GameMaker. When a book changes, change this file. A chapter
that tasks already use must keep its number.

A place is written "class" or "class:chapter", for example "b-lyk:7.1.3". The
chapter has no letter, because Γ7.6 exists in two books and a Greek Α or Β
cannot be told from a Latin one by eye.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _


@dataclass(frozen=True)
class Grade:
    key: str
    name: str
    letter: str
    chapters: dict[str, str]


GRADES = {grade.key: grade for grade in (
    Grade("c-gym", _("Gymnasium, Year 3"), "Γ", {
        "1.1": "Αναπαράσταση Δεδομένων και Χωρητικότητα Μονάδων Αποθήκευσης",
        "7.1": "Εισαγωγή στους Αλγορίθμους",
        "7.2": "Αναπαράσταση Αλγορίθμων με Λογικό Διάγραμμα",
        "7.3": "Προβλήματα Ακολουθιακής Δομής",
        "7.4": "Προβλήματα Δομής Διακλάδωσης",
        "7.6": "Η Γλώσσα Προγραμματισμού Python",
    }),
    Grade("a-lyk", _("Lyceum, Year 1"), "Α", {
        "7.1": "Ο Κύκλος Ανάπτυξης μιας Εφαρμογής/ενός Προγράμματος",
        "7.2": "Η Γλώσσα Προγραμματισμού Python",
        "7.3": "Προγράμματα ακολουθιακής δομής",
        "7.4": "Δομή Διακλάδωσης",
        "7.5": "Δομή Επανάληψης",
    }),
    Grade("b-lyk", _("Lyceum, Year 2"), "Β", {
        "1": "Αναπαράσταση Δεδομένων",
        "7.1.1": "Ξεκινώντας…",
        "7.1.2": "Τα Πρώτα Προγράμματα σε C++",
        "7.1.3": "Δομές Διακλάδωσης",
        "7.1.4": "Δομές Επανάληψης",
        "7.1.5": "Πίνακες",
    }),
    Grade("c-lyk", _("Lyceum, Year 3"), "Γ", {
        "1.1": "Δυαδικό Σύστημα Αρίθμησης",
        "7.1": "Επανάληψη ύλης Β΄ Λυκείου",
        "7.2": "Συμβολοσειρές (Strings)",
        "7.3": "Αρχεία (Files)",
        "7.4": "Συναρτήσεις (Functions)",
        "7.5": "Αλγόριθμοι Αναζήτησης (Searching Algorithms)",
        "7.6": "Αλγόριθμοι Ταξινόμησης (Sorting Algorithms)",
        "7.7": "Δισδιάστατοι Πίνακες (2D Arrays)",
        "7.8": "Εγγραφές (Structures)",
        "7.9": "Αφηρημένοι τύποι δεδομένων (Abstract data types)",
    }),
)}


def parse(place) -> tuple[str, str] | None:
    """("b-lyk", "7.1.3") from "b-lyk:7.1.3" or "b-lyk:Β7.1.3"; None if unknown."""
    if not isinstance(place, str):
        return None
    key, _colon, chapter = place.strip().partition(":")
    grade = GRADES.get(key.strip().lower())
    chapter = re.sub(r"^\D+", "", chapter.strip())
    if grade is None or (chapter and chapter not in grade.chapters):
        return None
    return grade.key, chapter


def join(grade: str, chapter: str) -> str:
    return f"{grade}:{chapter}" if chapter else grade


def sort_key(place: str) -> tuple:
    grade, _colon, chapter = place.partition(":")
    return (list(GRADES).index(grade) if grade in GRADES else len(GRADES),
            [int(n) for n in chapter.split(".") if n.isdigit()])


def chapter_label(grade: str, chapter: str) -> str:
    """"Β7.1.3 Δομές Διακλάδωσης"."""
    return f"{GRADES[grade].letter}{chapter} {GRADES[grade].chapters[chapter]}"


def choices(only=None) -> list[tuple[str, str, list[tuple[str, str]]]]:
    """(key, name, [(place, label)]) for the two dropdowns.

    With `only`, a set of places, just the classes and chapters in it.
    """
    found = []
    for key, grade in GRADES.items():
        chapters = [(join(key, number), chapter_label(key, number)) for number in grade.chapters
                    if only is None or join(key, number) in only]
        if only is None or chapters or key in only:
            found.append((key, grade.name, chapters))
    return found
