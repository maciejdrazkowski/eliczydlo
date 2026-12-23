"""Zapisy wiersza poleceń, które nie mają adaptera w `klienci/polecenia.py`.

`TYLKO_CLI` to polecenia serwisowe: zapis bez okna i strony jest tu zamierzony,
a powód jest w słowniku. `ZNANE_LUKI` to zapisy, które okno i strona powinny
dostać, ale jeszcze nie mają adaptera. Test `src/tests/test_parytet_cli_zapisy.py`
pilnuje, że każdy zapis bez adaptera ma wpis w jednym z dwóch słowników, że wpis
nie zostaje po powstaniu adaptera i że `ZNANE_LUKI` tylko maleje.
"""

#: Polecenie (podpolecenia po spacji) -> dlaczego nie ma go w oknie ani na stronie.
TYLKO_CLI: dict[str, str] = {
    # Tymczasowo: podgląd i zatwierdzenie przeliczenia roboczej listy. Okno i strona przyjdą w osobnym kroku i wtedy
    # ten wpis znika razem z adapterem w `klienci/polecenia.py`.
    "place lista przelicz": (
        "podgląd przeliczenia roboczej listy i jej zatwierdzenie z kodem z podglądu; okno i strona w następnym kroku"
    ),
    "jpk przenies-upo": (
        "serwis: przenosi UPO z wysyłki testowej, zapisane przed poprawką nazwy, na "
        "`...-TEST-UPO.xml`; jednorazowa naprawa plików, bezpieczna do ponowienia"
    ),
    "plik ponow": (
        "serwis: ponawia zapis plików, których wpis jest w dzienniku, a plik na dysku "
        "nie powstał (zamknięty w Excelu, brak miejsca); odzyskiwanie po awarii"
    ),
    "podmiot zarejestruj": (
        "serwis: dopisuje do rejestru podmiot założony przed wprowadzeniem rejestru; "
        "jednorazowe uzupełnienie instalacji"
    ),
    "serwis migruj": (
        "serwis: ręczna migracja bazy przy `migracja_przy_starcie = false`, ze zrzutem "
        "przed migracją; działa na serwerze, nie w oknie"
    ),
    "serwis przepisz-sciezki": (
        "serwis: prefiks ścieżek plików w bazie po przeniesieniu na inną maszynę; bez "
        "`--wykonaj` to tylko próba"
    ),
    "web konto-zaloz": (
        "konto strony zakładane z terminala na serwerze (hasło przez getpass, jednorazowy "
        "link); strona nie ma formularza rejestracji konta"
    ),
    "web konto-odblokuj": (
        "zdjęcie blokady konta strony po złych drugich składnikach; czynność administratora "
        "serwera z terminala"
    ),
    "web konto-resetuj-2fa": (
        "utrata telefonu: reset drugich składników konta strony z terminala; bez ścieżki "
        "przez e-mail"
    ),
    "web konto-zmien-haslo": (
        "zmiana hasła konta strony z terminala (getpass), która unieważnia sesje konta; "
        "czynność administratora serwera"
    ),
    "zdalnie": (
        "wykonawca serwera łącza okna zdalnego (`eliczydlo zdalnie`): odbiera żądania przez "
        "ssh i sam woła adaptery; to proces serwera, nie polecenie z okna"
    ),
}

#: Polecenie zapisu bez adaptera -> czego brakuje w oknie i na stronie.
ZNANE_LUKI: dict[str, str] = {
}
