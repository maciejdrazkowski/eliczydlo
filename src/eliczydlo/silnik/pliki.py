"""Plik załączony do wyniku: nazwa, typ MIME i treść w bajtach."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Plik:
    nazwa: str
    typ_mime: str
    tresc: bytes
