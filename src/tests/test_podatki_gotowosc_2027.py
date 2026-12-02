"""Co program robi z datą, na którą nie ma jeszcze przepisów.

Pytanie, na które ten plik odpowiada, jest jedno i bardzo konkretne:
15 lutego 2027 r. program dostaje polecenie policzenia zaliczki. Kwoty
ZUS na rok składkowy 2027/2028 nie są jeszcze ogłoszone. Czy program
odmówi, czy policzy po cichu kwotą z 2026 r.?

Cicha ekstrapolacja byłaby najgorszym z możliwych zachowań: wynik
wyglądałby normalnie, trafiłby do zaliczki i do księgi, a rozjazd
wyszedłby dopiero przy rozliczeniu rocznym albo przy kontroli. Odmowa
jest niewygodna i widoczna — i o to chodzi.

Mechanizm odmowy (`BrakRegulyError`) istniał w rejestrze od; te
testy dokładają mu pokrycie na dacie, która naprawdę nadejdzie, oraz
pokrywają dołożony inwentarz braków."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.podatki import rejestr_regul, stawki
from eliczydlo.podatki.rejestr_regul import BrakRegulyError

#: Dzień z lutego 2027 r. — pierwszy miesiąc roku składkowego 2027/2028,
#: czyli pierwszy miesiąc, którego program NIE umie policzyć.
LUTY_2027 = date(2027, 2, 15)

#: Styczeń 2027 r. — pułapka. Wygląda na „nowy rok, nowe kwoty", a należy
#: jeszcze do roku składkowego 2026/2027.
STYCZEN_2027 = date(2027, 1, 15)


def test_kwota_spoza_zakresu_konczy_sie_odmowa_a_nie_stara_stawka():
    """Sedno: 432,54 zł NIE MOŻE wyciec na luty 2027."""
    with pytest.raises(BrakRegulyError) as wyjatek:
        rejestr_regul.wartosc(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, LUTY_2027)

    komunikat = str(wyjatek.value)
    assert "skladka_zdrowotna_minimum" in komunikat, (
        "komunikat ma powiedzieć, KTÓREJ reguły brakuje"
    )
    assert "2027-02-15" in komunikat, (
        "komunikat ma powiedzieć, NA JAKI DZIEŃ jej brakuje"
    )
    assert "432.54" not in komunikat


def test_odmawia_kazda_sciezka_odczytu_kwoty():
    """`wartosc` i `obowiazujaca` to dwie ścieżki do tej samej wartości.

    Gdyby domknięta była tylko jedna, wystarczyłoby wywołać drugą, żeby
    obejść odmowę — a jest ona wołana wprost w `podatki/deklaracja.py`."""
    for klucz in rejestr_regul.brakujace(LUTY_2027):
        with pytest.raises(BrakRegulyError):
            rejestr_regul.wartosc(klucz, LUTY_2027)
        with pytest.raises(BrakRegulyError):
            rejestr_regul.obowiazujaca(klucz, LUTY_2027)


def test_obowiazujace_milczy_o_brakach_i_dlatego_nie_wolno_go_pytac_o_gotowosc():
    """Pinuje zachowanie, które łatwo wziąć za odpowiedź na inne pytanie.

    `obowiazujace` zwraca na luty 2027 trzy reguły zamiast sześciu i
    NIC nie mówi o brakujących trzech. Nie jest to defekt — funkcja służy
    do wypisania listy, nie do liczenia — ale bywa mylona z inwentarzem,
    więc różnica jest tu przybita testem, a nie zdaniem w docstringu."""
    widok = rejestr_regul.obowiazujace(LUTY_2027)
    assert len(widok) < len(rejestr_regul.klucze_regul())
    assert set(rejestr_regul.brakujace(LUTY_2027)).isdisjoint(
        {r.klucz for r in widok}
    )


def test_inwentarz_nazywa_brakujace_reguly_na_luty_2027():
    """Inwentarz jako funkcja, nie akapit — akapit starzeje się po cichu."""
    braki = set(rejestr_regul.brakujace(LUTY_2027))

    assert braki == {
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    }, (
        "brakuje dokładnie tego, co ZUS i Minister Finansów ogłaszają co "
        "roku; stawki ustawowe (19%, 4,9%, 9%) są bezterminowe"
    )


def test_inwentarz_pokazuje_dokad_siegaja_zakodowane_przepisy():
    """Pytanie zadawane w sierpniu: co trzeba zdobyć przed styczniem."""
    stany = {s.klucz: s for s in rejestr_regul.inwentarz(LUTY_2027)}
    assert set(stany) == set(rejestr_regul.klucze_regul()), (
        "inwentarz pomijający klucz byłby inwentarzem, który uspokaja"
    )

    minimum = stany[rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM]
    assert minimum.znana is False
    assert minimum.bezterminowa is False
    assert minimum.koniec_zakodowanego_okresu == date(2027, 1, 31), (
        "koniec roku składkowego 2026/2027 — nie 31 grudnia"
    )
    assert minimum.ostatnia_zakodowana.wartosc == Decimal("432.54")

    limit = stany[rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY]
    assert limit.koniec_zakodowanego_okresu == date(2026, 12, 31), (
        "limit odliczenia idzie za rokiem KALENDARZOWYM — wygasa o półtora "
        "miesiąca wcześniej niż minimalna składka"
    )

    stawka = stany[rejestr_regul.PIT_LINIOWY_STAWKA]
    assert stawka.znana is True
    assert stawka.bezterminowa is True
    assert stawka.koniec_zakodowanego_okresu is None


def test_styczen_2027_liczy_sie_jeszcze_kwota_roku_skladkowego_2026_2027():
    """Pułapka „nowy rok, nowe kwoty".

    Styczeń 2027 to ostatni miesiąc roku składkowego 2026/2027 i liczy
    się kwotą 432,54 zł. Gdyby ktoś kiedyś zamienił rejestr z powrotem na
    plik-na-rok-kalendarzowy, ten test upadnie jako pierwszy."""
    assert rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, STYCZEN_2027
    ) == Decimal("432.54")

    assert set(rejestr_regul.brakujace(STYCZEN_2027)) == {
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    }, (
        "w styczniu 2027 brakuje już limitu odliczenia (rok kalendarzowy), "
        "ale minimalna składka i jej podstawa są jeszcze znane"
    )


def test_raport_gotowosci_mowi_wprost_o_odmowie_i_nazywa_zrodla():
    """Właściciel czyta ten wydruk, nie kod — ma z niego wiedzieć, czego
    szukać i co się stanie, jeśli tego nie znajdzie."""
    tekst = "\n".join(rejestr_regul.raport_gotowosci(LUTY_2027))

    assert "2027-02-15" in tekst
    assert "ODMÓWI" in tekst
    for klucz in rejestr_regul.brakujace(LUTY_2027):
        assert klucz in tekst
    assert "ZUS" in tekst, "wydruk ma nazwać źródło, w którym szukać kwoty"
    assert "Obwieszczenie" in tekst

    czysty = "\n".join(rejestr_regul.raport_gotowosci(date(2026, 7, 1)))
    assert "ODMÓWI" not in czysty
    assert "BRAK " not in czysty


def test_modul_stawek_na_rok_nie_moze_wyprzedzic_rejestru():
    """Bezpiecznik na następny rok, nie na dziś.

    `stawki_{rok}.py` jest widokiem na rejestr. Gdyby ktoś dodał
    `stawki_2027.py`, zanim w rejestrze pojawią się reguły na 2027 r.,
    powstałby moduł udający gotowość — import by przeszedł na tych
    kluczach, które są bezterminowe, a brak wyszedłby dopiero przy
    liczeniu. Ten test wiąże jedno z drugim: istnieje moduł stawek na rok
    ⇒ rejestr zna na ten rok komplet kluczy."""
    for rok in range(2026, 2036):
        if not stawki.czy_dostepne(rok):
            continue
        braki = rejestr_regul.brakujace(date(rok, 7, 1))
        assert not braki, (
            f"istnieje podatki/stawki_{rok}.py, ale rejestr nie zna na "
            f"{rok} r. reguł: {', '.join(braki)}"
        )


def test_kanarek_dzisiejsze_reguly_sa_kompletne():
    """Jedyny test w tym pliku, który pyta rejestr o DZISIAJ, nie o
    utrwaloną datę z przeszłości albo przyszłości.

    Wszystkie testy powyżej są zielone już dziś i zostaną
    zielone na zawsze, bo sprawdzają zachowanie NA konkretny, zamrożony
    dzień — dowodzą, że mechanizm odmowy działa, ale same z siebie nie
    ostrzegą, kiedy nadejdzie dzień, w którym zaczyna to mieć znaczenie.
    Ten test pyta inaczej: „czy rejestr zna WSZYSTKO, co potrzebne, żeby
    policzyć DZIŚ" — i dopóki `date.today` mieści się w zakodowanych
    oknach dat, jest zielony razem z resztą pakietu.

    Pierwsza reguła, której zakodowany koniec mija, to limit odliczenia
    składki zdrowotnej — 31.12.2026 (rok kalendarzowy, nie składkowy;
    patrz `SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY` w rejestrze). Jeżeli
    nikt nie dopisze reguły na 2027 r., ten test zaczerwienieni się SAM,
    bez zmiany choćby jednej linijki kodu, w dniu, w którym `date.today`
    przekroczy tę granicę — czyli już 1 stycznia 2027 r., a nie dopiero
    1 lutego, kiedy wygasają minimalna składka i jej podstawa. Nie jest to
    test, który pada zawsze: w całym 2026 r. (i w styczniu 2027 r., zanim
    minie termin limitu) przechodzi, bo rejestr sięga dalej niż dziś."""
    braki = rejestr_regul.brakujace(date.today())
    assert not braki, (
        "rejestr reguł przepisowych nie zna NA DZIŚ ("
        f"{date.today().isoformat()}) wartości dla: {', '.join(braki)}. "
        "Zobacz docs, sekcja "
        "„Czego program nie wie o roku 2027\" — tam jest napisane, skąd "
        "wziąć brakującą kwotę i z jakiego dokumentu źródłowego."
    )
