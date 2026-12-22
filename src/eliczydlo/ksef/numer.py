"""Postać numeru KSeF (`TNumerKSeF` ze schematów MF): jedno miejsce dla JPK i dla numerów wpisywanych ręcznie."""

from __future__ import annotations

import re

WZOR_NUMERU_KSEF = re.compile(
    r"([1-9]((\d[1-9])|([1-9]\d))\d{7}|M\d{9}|[A-Z]{3}\d{7})-(20[2-9][0-9]|2[1-9][0-9]{2}|[3-9][0-9]{3})"
    r"(0[1-9]|1[0-2])(0[1-9]|[1-2][0-9]|3[0-1])-([0-9A-F]{6})-?([0-9A-F]{6})-([0-9A-F]{2})"
)


def suma_kontrolna_ksef(czesc: str) -> str:
    """CRC-8 (wielomian 0x07, wartość początkowa 0x00) z części danych numeru: NIP, data i 12 znaków technicznych,
    czyli 32 pierwsze znaki numeru. Zapis dwuznakowy HEX, wielkimi literami, jak w dokumentacji MF."""
    crc = 0
    for bajt in czesc.encode("ascii"):
        crc ^= bajt
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return f"{crc:02X}"


def blad_numeru_ksef(nr: str, nip_sprzedawcy: str | None) -> str | None:
    """Powód, dla którego `nr` nie jest numerem KSeF faktury wystawionej przez `nip_sprzedawcy`, albo None, gdy jest.

    Dokumentacja MF (faktury/numer-ksef.md): 35 znaków, NIP sprzedawcy na początku, suma kontrolna CRC-8 na końcu.
    Sam wzorzec (`WZOR_NUMERU_KSEF`) nie łapie przepisanego znaku ani numeru cudzej faktury."""
    if len(nr) != 35 or not WZOR_NUMERU_KSEF.fullmatch(nr):
        return "numer ma 35 znaków w postaci NIP-RRRRMMDD-XXXXXXXXXXXX-SS (cyfry i wielkie litery od A do F)"
    if nr[:10] != nip_sprzedawcy:
        return f"zaczyna się od NIP {nr[:10]}, a faktura ma NIP sprzedawcy {nip_sprzedawcy or 'brak'}"
    if nr[-2:] != suma_kontrolna_ksef(nr[:32]):
        return "suma kontrolna się nie zgadza, więc przepisano co najmniej jeden znak"
    return None
