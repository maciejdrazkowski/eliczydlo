"""Wydruk kontrolny zeznania PIT-36L w XML.

Jedno źródło tekstu dla wiersza poleceń (`podatki pit36l-xml`), okna i
strony: dane podatnika, urząd, adres (do sprawdzenia właściwości urzędu)
i każda pozycja pliku, a pod spodem ścieżka zapisanego pliku i jego
SHA-256. Funkcja niczego nie liczy i niczego nie zapisuje — formatuje
wynik `uslugi.podatki.zeznanie_pit36l_xml`, więc trzy powłoki pokazują
ten sam tekst (AGENTS.md, reguła twarda 4)."""

from __future__ import annotations

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.uslugi.podatki import ZeznaniePit36LXml

#: Zdanie pod każdym wynikiem (sukces i odmowa) w oknie i na stronie.
# Wysyłka testowa do bramki to osobna ścieżka; plik do
#: urzędu wysyła właściciel sam.
ZDANIE_WYSYLKA_WLASCICIELA = (
    "Program pliku do urzędu nie wysyła — plik wysyła właściciel sam "
    "(e-Urząd Skarbowy albo e-Deklaracje)."
)


def wydruk_kontrolny(wynik: ZeznaniePit36LXml) -> str:
    """Tekst wydruku kontrolnego (bez końcowego znaku nowej linii)."""
    p = wynik.podatnik
    linie = [
        f"Zeznanie PIT-36L(21) za {wynik.rok} z załącznikiem PIT/B — wydruk kontrolny",
        f"Wzór: schemat {wynik.wzor.wersja_schemy}, {wynik.wzor.zrodlo}",
        (
            "Cel złożenia: 2 — korekta złożonego zeznania (plik obok złożonego)"
            if wynik.cel_zlozenia == 2
            else "Cel złożenia: 1 — złożenie zeznania (korektę składa się poleceniem z --korekta)"
        ),
        f"Podatnik: {p.imie} {p.nazwisko}, NIP {p.nip}, data urodzenia {p.data_urodzenia}",
        f"Adres zamieszkania (config.toml): {wynik.adres_zamieszkania}",
        (
            f"Urząd skarbowy (KodUrzedu): {p.kod_urzedu} — sprawdź, czy to urząd właściwy "
            "dla adresu zamieszkania w dniu złożenia (art. 45 ust. 1b ustawy o PIT)."
        ),
        "",
        "| Poz. | Opis | Kwota |",
        "|---|---|---|",
    ]
    for tekst in wynik.pozycje.tekstowe:
        linie.append(f"| {tekst.poz} | {tekst.tekst} | — |")
    for poz in wynik.pozycje.zeznanie:
        linie.append(f"| {poz.poz} | {poz.opis} | {formatuj_kwote(poz.kwota)} zł |")
    for poz in wynik.pozycje.pitb:
        linie.append(f"| PIT/B {poz.poz} | {poz.opis} | {formatuj_kwote(poz.kwota)} zł |")
    linie += [
        "",
        (
            "PYTANIE: czy w roku było zbycie składnika majątku (sprzedaż środka trwałego, "
            "wyposażenia powyżej 1 500 zł albo składnika o okresie używania do roku)? "
            "Program widzi tylko środki trwałe z ewidencji. Jeśli zbycie było, PIT/B "
            "wymaga poz. 36–37, których program nie wylicza — tego pliku nie składaj, "
            "złóż zeznanie ręcznie z wydruku `podatki pit36l --rok`."
        ),
        "",
        (
            "Plik zawiera element Pouczenia = 1 (akceptacja pouczeń wzoru) — "
            "akceptuje je osoba, która plik składa."
        ),
        "Program pliku nie wysyła.",
        f"Zapisano: {wynik.sciezka}",
        f"SHA-256: {wynik.sha256}",
    ]
    return "\n".join(linie)
