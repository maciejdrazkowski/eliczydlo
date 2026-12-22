"""Fikcyjne dane osoby do zgłoszenia ZUA i ZZA dla testów: wszystkie pola usługi `zapisz_dane_zgloszenia_osoby`.

Adres zamieszkania i do korespondencji zostają puste, bo są takie jak zameldowania (tak jak na formularzu).
Dane są wymyślone: nazwisko, adres i kody nie należą do żadnej osoby.
"""

from __future__ import annotations

#: Wartości wpisywane przez człowieka, tak jak trafiają do usługi.
DANE_OSOBY: dict[str, str] = {
    "nazwisko_rodowe": "Testowa",
    "obywatelstwo": "polskie",
    "kod_zawodu": "214301",
    "kod_oddzialu_nfz": "07R",
    "zameldowanie_kod": "00-001",
    "zameldowanie_miejscowosc": "Testowo",
    "zameldowanie_gmina": "Gmina Testowa",
    "zameldowanie_ulica": "Testowa",
    "zameldowanie_dom": "1",
    "zameldowanie_lokal": "",
    "zameldowanie_telefon": "",
    "zamieszkanie_kod": "",
    "zamieszkanie_miejscowosc": "",
    "zamieszkanie_gmina": "",
    "zamieszkanie_ulica": "",
    "zamieszkanie_dom": "",
    "zamieszkanie_lokal": "",
    "zamieszkanie_telefon": "",
    "korespondencja_kod": "",
    "korespondencja_miejscowosc": "",
    "korespondencja_ulica": "",
    "korespondencja_dom": "",
    "korespondencja_lokal": "",
    "korespondencja_telefon": "",
}

#: To samo co `DANE_OSOBY`, wprost w kolumnach karty: kod pocztowy bez myślnika, jak zapisuje usługa.
SQL_DANE_OSOBY = (
    "UPDATE ubezpieczony SET nazwisko_rodowe = 'Testowa', obywatelstwo = 'polskie', kod_zawodu = '214301', "
    "kod_oddzialu_nfz = '07R', zameldowanie_kod = '00001', zameldowanie_miejscowosc = 'Testowo', "
    "zameldowanie_gmina = 'Gmina Testowa', zameldowanie_ulica = 'Testowa', zameldowanie_dom = '1'"
)


def argumenty_cli(*, bez: tuple[str, ...] = ()) -> list[str]:
    """Argumenty `place osoba dane` z `DANE_OSOBY`. PESEL idzie na wejście standardowe, nie argumentem. Puste wartości i pola z `bez` nie idą na linię poleceń."""
    argumenty: list[str] = []
    for klucz, wartosc in DANE_OSOBY.items():
        if wartosc and klucz not in bez:
            argumenty += [f"--{klucz.replace('_', '-')}", wartosc]
    return argumenty
