"""Co program robi z datą, na której nie ma jeszcze przepisów.

Pytanie, na które ten plik odpowiada, jest jedno i bardzo konkretne:
15 lutego 2028 r. program dostaje polecenie policzenia zaliczki. Kwoty
ZUS na rok składkowy 2028/2029 nie są jeszcze ogłoszone. Czy program
odmówi, czy policzy po cichu kwotą z 2027 r.?

Cicha ekstrapolacja byłaby najgorszym z możliwych zachowań: wynik
wyglądałby normalnie, trafiłby do zaliczki i do księgi, a rozjazd
wyszedłby dopiero przy rozliczeniu rocznym albo przy kontroli. Odmowa
jest niewygodna i widoczna — i o to chodzi.

Mechanizm odmowy (`podatki.brak_reguly`) istniał w rejestrze od początku; te
testy dokładają mu pokrycie na dacie, która naprawdę nadejdzie, oraz
pokrywają dołożony inwentarz braków. Pierwszym dniem poza horyzontem był
15 lutego 2027 r., gdy rejestr nie znał jeszcze roku składkowego 2027/2028
(rozporządzenie o minimalnym wynagrodzeniu Dz.U. 2026 poz. 1213 i
obwieszczenie M.P. 2026 poz. 1163), więc horyzont przesunął się o rok,
a ten plik poszedł za nim. Wartości na 2027 r. pilnuje
`test_podatki_stawki_2027.py`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul, stawki

#: Dzień z lutego 2028 r. — pierwszy miesiąc roku składkowego 2028/2029,
#: czyli pierwszy miesiąc, którego program NIE umie policzyć.
LUTY_2028 = date(2028, 2, 15)

#: Styczeń 2028 r. — pułapka w połowie drogi: minimum składki jeszcze
#: znane (koniec roku składkowego 2027/2028), limit odliczenia już nie.
STYCZEN_2028 = date(2028, 1, 15)

#: Styczeń 2027 r. — pułapka „nowy rok, nowe kwoty": wygląda na nowy
#: rok składkowy, a należy jeszcze do roku 2026/2027.
STYCZEN_2027 = date(2027, 1, 15)


def test_kwota_spoza_zakresu_konczy_sie_odmowa_a_nie_stara_stawka():
    """Sedno: 445,50 zł NIE MOŻE wyciec na luty 2028."""
    with pytest.raises(PodatkiError) as wyjatek:
        rejestr_regul.wartosc(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, LUTY_2028)

    komunikat = str(wyjatek.value)
    assert "skladka_zdrowotna_minimum" in komunikat, (
        "komunikat ma powiedzieć, KTÓREJ reguły brakuje"
    )
    assert "2028-02-15" in komunikat, (
        "komunikat ma powiedzieć, NA JAKI DZIEŃ jej brakuje"
    )
    assert "445.50" not in komunikat


def test_odmowa_mowi_skad_wziac_brakujaca_wartosc():
    """Odmowa bez wskazania źródła zostawia właściciela z pytaniem „to
    gdzie mam tego szukać". Komunikat nazywa akt, z którego wartość
    wziąć, innym zdaniem dla komunikatu ZUS niż dla obwieszczenia
    Ministra Finansów — to dwa różne dokumenty, ogłaszane w różnych
    terminach."""

    def komunikat(klucz: str) -> str:
        with pytest.raises(PodatkiError) as wyjatek:
            rejestr_regul.wartosc(klucz, LUTY_2028)
        return str(wyjatek.value)

    assert "Skąd wziąć wartość" in komunikat(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM)
    assert "ZUS" in komunikat(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM)
    assert "Monitor Polski" in komunikat(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    )
    assert "art. 30c ust. 2c ustawy o PIT" in komunikat(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    )


def test_kazdy_klucz_rejestru_ma_wskazane_zrodlo():
    """Klucz bez wpisu w `GDZIE_SZUKAC` dostałby odmowę, która mówi „nie
    wiem" także o tym, gdzie szukać. Nowa reguła bez źródła pada tutaj,
    nie u właściciela w dniu odmowy."""
    assert set(rejestr_regul.GDZIE_SZUKAC) == set(rejestr_regul.klucze_regul())
    for klucz, zrodlo in rejestr_regul.GDZIE_SZUKAC.items():
        assert zrodlo.strip(), klucz
    assert "nieznany" in rejestr_regul.gdzie_szukac("klucz_spoza_rejestru")


def test_odmawia_kazda_sciezka_odczytu_kwoty():
    """`wartosc` i `obowiazujaca` to dwie ścieżki do tej samej wartości.

    Gdyby domknięta była tylko jedna, wystarczyłoby wywołać drugą, żeby
    obejść odmowę — a jest ona wołana wprost w `podatki/deklaracja.py`."""
    for klucz in rejestr_regul.brakujace(LUTY_2028):
        with pytest.raises(PodatkiError):
            rejestr_regul.wartosc(klucz, LUTY_2028)
        with pytest.raises(PodatkiError):
            rejestr_regul.obowiazujaca(klucz, LUTY_2028)


def test_obowiazujace_milczy_o_brakach_i_dlatego_nie_wolno_go_pytac_o_gotowosc():
    """Pinuje zachowanie, które łatwo wziąć za odpowiedź na inne pytanie.

    `obowiazujace` zwraca na luty 2028 reguły bezterminowe i NIC nie mówi
    o brakujących czterech. Nie jest to defekt — funkcja służy do wypisania
    listy, nie do liczenia — ale bywa mylona z inwentarzem, więc różnica
    jest tu przybita testem, a nie zdaniem w docstringu."""
    widok = rejestr_regul.obowiazujace(LUTY_2028)
    assert len(widok) < len(rejestr_regul.klucze_regul())
    assert set(rejestr_regul.brakujace(LUTY_2028)).isdisjoint(
        {r.klucz for r in widok}
    )


def test_inwentarz_nazywa_brakujace_reguly_na_luty_2028():
    """Inwentarz jako funkcja, nie akapit — akapit starzeje się po cichu."""
    braki = set(rejestr_regul.brakujace(LUTY_2028))

    assert braki == {
        rejestr_regul.FGSP_STAWKA,
        rejestr_regul.FP_STAWKA,
        rejestr_regul.FS_STAWKA,
        rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM,
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
        rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113,
        rejestr_regul.MINIMALNE_WYNAGRODZENIE,
        rejestr_regul.MINIMALNA_STAWKA_GODZINOWA,
        rejestr_regul.PIT_IKZE_LIMIT_JDG,
        rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
        rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE,
        rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
    }, (
        "brakuje dokładnie tego, co ZUS i Minister Finansów ogłaszają co "
        "roku (minimalne wynagrodzenie i minimalna stawka godzinowa to coroczne "
        "rozporządzenia RM, tak jak podstawa minimalnej składki; prognoza i kwota ograniczenia "
        "też są tylko zakodowane do końca 2027 r.), limitu VAT domkniętego "
        "na koniec 2027 r. oraz FP, FS i FGŚ z ustaw budżetowych za rok "
        "2026 (FGŚ na podstawie art. 29 ust. 2 ustawy o ochronie roszczeń "
        "pracowniczych), którą 06.12.2026 jeszcze nie ogłoszono (trzy klucze); "
        "przeciętne wynagrodzenie GUS za IV kwartał 2027 r. (jeden klucz, obwieszczenie w styczniu 2028 r.); "
        "próg sprzedaży konsumentom z rozporządzenia o kasach kończy się razem ze "
        "zwolnieniem 31.12.2027 (jeden klucz); limit wpłat na IKZE JDG na 2028 r. (okno 2027 zamknięte 31.12.2027, jeden klucz); stawki ustawowe "
        "(19%, 4,9%, 9%) są bezterminowe"
    )


def test_inwentarz_pokazuje_dokad_siegaja_zakodowane_przepisy():
    """Pytanie zadawane w sierpniu 2027: co trzeba zdobyć przed styczniem
    2028."""
    stany = {s.klucz: s for s in rejestr_regul.inwentarz(LUTY_2028)}
    # Inwentarz pomija klucze z zakresem WEZWANIA (odsetki z okien półrocznych, których rok kalendarzowy
    # nie domknie) i klucze z zakresem OBWIESZCZENIA (przeciętne wynagrodzenie GUS, którego brak program
    # zgłasza przy wyliczeniu). Pominięcie czegokolwiek innego byłoby cichą dziurą, która uspokaja.
    pominiete = set(rejestr_regul.klucze_regul()) - set(stany)
    wezwania = {
        rejestr_regul.ODSETEKI_HANDLOWE_STOPA,
        rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA,
        rejestr_regul.OPLATA_ZA_POLECENIE,
    }
    obwieszczenia = {r.klucz for r in rejestr_regul.REGULY if r.zakres == rejestr_regul.ZAKRES_OBWIESZCZENIA}
    assert wezwania <= pominiete, "klucze z zakresem WEZWANIA muszą być poza inwentarzem"
    assert pominiete <= wezwania | obwieszczenia, (
        "inwentarz może pominąć wyłącznie klucze z zakresem WEZWANIA albo OBWIESZCZENIA"
    )

    minimum = stany[rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM]
    assert minimum.znana is False
    assert minimum.bezterminowa is False
    assert minimum.koniec_zakodowanego_okresu == date(2028, 1, 31), (
        "koniec roku składkowego 2027/2028 — nie 31 grudnia"
    )
    assert minimum.ostatnia_zakodowana.wartosc == Decimal("445.50")

    limit = stany[rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY]
    assert limit.koniec_zakodowanego_okresu == date(2027, 12, 31), (
        "limit odliczenia idzie za rokiem KALENDARZOWYM — wygasa o półtora "
        "miesiąca wcześniej niż minimalna składka"
    )

    stawka = stany[rejestr_regul.PIT_LINIOWY_STAWKA]
    assert stawka.znana is True
    assert stawka.bezterminowa is True
    assert stawka.koniec_zakodowanego_okresu is None


def test_styczen_2028_zna_jeszcze_minimum_skladki_nie_zna_limitu():
    """Pułapka „nowy rok, nowe kwoty”, połowa drogi.

    Styczeń 2028 to ostatni miesiąc roku składkowego 2027/2028: minimum
    445,50 zł jeszcze obowiązuje, limit odliczenia na 2028 r. i limit
    zwolnienia z VAT (okna rokolarne) już nie są znane. FP+FS z ustawy
    budżetowej też już nie są znane na 2028 r. (okno reguły kończy się
    31.12.2026), choć i tak wcześniej odmówiłyby od 2027 r. Gdyby ktoś
    zamienił rejestr z powrotem na plik-na-rok-kalendarzowy, ten test
    upadnie jako pierwszy."""
    assert rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, STYCZEN_2028
    ) == Decimal("445.50")
    assert rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, STYCZEN_2028
    ) == Decimal("4950.00")
    # Próg odsetek w ZUS liczy się z minimalnego wynagrodzenia roku
    # KALENDARZOWEGO, więc w styczniu 2028 ten klucz też jest już pusty,
    # tak samo jak limit odliczenia. Prognoza i kwota ograniczenia rocznej
    # podstawy mają okna domknięte na koniec 2027 r. — z tej samej przyczyny.

    assert rejestr_regul.brakujace(STYCZEN_2028) == (
        rejestr_regul.FGSP_STAWKA,
        rejestr_regul.FP_STAWKA,
        rejestr_regul.FS_STAWKA,
        rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM,
        rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113,
        rejestr_regul.MINIMALNA_STAWKA_GODZINOWA,
        rejestr_regul.MINIMALNE_WYNAGRODZENIE,
        rejestr_regul.PIT_IKZE_LIMIT_JDG,
        rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
        rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
        rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE,
    ), (
        "w styczniu 2028 brakuje już minimalnego wynagrodzenia i minimalnej stawki godzinowej na 2028 r., "
        "przeciętnego wynagrodzenia GUS do składki ryczałtu na 2028 r., "
        "limitu odliczenia, limitu wpłat na IKZE JDG na 2028 r., limitu VAT (wszystkie idzą za rokiem "
        "kalendarzowym), próg sprzedaży konsumentom (zwolnienie do 31.12.2027), FP+FS (okno reguły zamknięte na 2026 r.) oraz "
        "prognozy i kwoty ograniczenia (zakodowane do 2027 r.), ale "
        "minimalna składka i jej podstawa są jeszcze znane"
    )


def test_styczen_2027_liczy_sie_jeszcze_kwota_roku_skladkowego_2026_2027():
    """Pierwsza połowa tej samej pułapki, na roku już ogłoszonym.

    Styczeń 2027 to ostatni miesiąc roku składkowego 2026/2027 i liczy
    się kwotą 432,54 zł, choć luty 2027 ma już 445,50 zł. Limit odliczenia
    na 2027 r. jest już ogłoszony, więc styczeń 2027 jest dniem
    PEŁNYM dla składki zdrowotnej. Braki to FP, FS i FGŚP, bo ustawy
    budżetowe na 2027 r. nie są jeszcze ogłoszone (patrz
    `FP_STAWKA`, `FS_STAWKA` i `FGSP_STAWKA`), więc FP za 2027 program
    nie policzy, choć składkę zdrowotną tak. Do tego przeciętne wynagrodzenie GUS za IV kwartał
    2026 r. (`RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW`): obwieszczenie ogłasza się dopiero w styczniu
    2027 r., więc składkę ryczałtu na 2027 r. program odmawia, a składki minimalnej nie dotyczy."""
    assert rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, STYCZEN_2027
    ) == Decimal("432.54")
    assert rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, STYCZEN_2027
    ) == Decimal("15100.00")
    # Świadczenie rodzicielskie (art. 17c ust. 5) jest bezterminowe, więc na 2027 r. kwoty nie brakuje.
    assert rejestr_regul.brakujace(STYCZEN_2027) == (
        rejestr_regul.FGSP_STAWKA,
        rejestr_regul.FP_STAWKA,
        rejestr_regul.FS_STAWKA,
        rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
    )


def test_raport_gotowosci_mowi_wprost_o_odmowie_i_nazywa_zrodla():
    """Właściciel czyta ten wydruk, nie kod — ma z niego wiedzieć, czego
    szukać i co się stanie, jeśli tego nie znajdzie."""
    tekst = "\n".join(rejestr_regul.raport_gotowosci(LUTY_2028))

    assert "2028-02-15" in tekst
    assert "ODMÓWI" in tekst
    for klucz in rejestr_regul.brakujace(LUTY_2028):
        assert klucz in tekst
    assert "gdzie szukać" in tekst
    assert "ZUS" in tekst, "wydruk ma nazwać źródło, w którym szukać kwoty"
    assert "Obwieszczenie" in tekst

    # Grudzień 2026 to ostatni dzień „czysty”: nic nie trzeba zdobyć, wydruk nie straszy.
    # Klucze zaczynające się 1.01.2027 (punkt 1 lit. b, stawka podmiotu powiązanego przy punkcie 4)
    # są w wydruku jako BRAK bez zadania do wykonania, bo przepis dla 2026 r. ich nie zna.
    czysty = "\n".join(rejestr_regul.raport_gotowosci(date(2026, 12, 1)))
    assert "ODMÓWI" not in czysty
    assert "DO ZDOBYCIA" not in czysty
    assert "ryczalt_stawka_pkt_1b" in czysty

    # Od 2027 r. brakuje FP+FS (ustawy budżetowe) — raport mówi to wprost i każe szukać ustawy budżetowej.
    czeka_na_ustawe = "\n".join(rejestr_regul.raport_gotowosci(date(2027, 7, 1)))
    assert "ODMÓWI" in czeka_na_ustawe
    assert "fp_stawka" in czeka_na_ustawe
    assert "ustawy budżetowej" in czeka_na_ustawe
    assert "fs_stawka" in czeka_na_ustawe
    assert "DO ZDOBYCIA" in czeka_na_ustawe


def test_modul_stawek_na_rok_nie_moze_wyprzedzic_rejestru():
    """Bezpiecznik na następny rok, nie na dziś.

    `stawki_{rok}.py` jest widokiem na rejestr i czyta go przy imporcie.
    Gdyby ktoś dodał `stawki_2028.py`, zanim w rejestrze pojawią się reguły
    na 2028 r., import odmówiłby przez `podatki.brak_reguly`, a
    `stawki.pobierz_modul_stawek` zamienia go na `podatki.brak_stawek_dla_roku` —
    czyli `czy_dostepne(2028)` mówi „nie", zanim jakiekolwiek wyliczenie
    sięgnie po stawkę. Ten test wiąże jedno z drugim: rok uznany za
    dostępny ⇒ rejestr zna na niego komplet kluczy."""
    assert stawki.czy_dostepne(2028) is False
    for rok in range(2026, 2036):
        if not stawki.czy_dostepne(rok):
            continue
        # FP, FS i FGŚ to knowingly-niekompletne klucze: stawki idą z
        # ustaw budżetowych (FGŚ na podstawie art. 29 ust. 2 ustawy o
        # ochronie roszczeń pracowniczych), które na rok przyszły jeszcze
        # nie muszą być ogłoszone, a moduł stawek (składka zdrowotna)
        # żadnej z tych trzech nie czyta. Kwota świadczenia rodzicielskiego (art. 17c
        # ust. 5) jest bezterminowa i też nie wchodzi do modułu.
        # Odmowę za FP/FS bierze `_skladka_fp_fs`, nie moduł stawek.
        braki = rejestr_regul.brakujace(date(rok, 7, 1))
        # Przeciętne wynagrodzenie GUS czyta `podatki/ryczalt.py` (składka ryczałtu), a nie moduł stawek,
        # i obwieszczenie na rok ogłasza się w styczniu tego roku: to też brak znany z góry.
        assert set(braki) <= {
            rejestr_regul.FGSP_STAWKA,
            rejestr_regul.FP_STAWKA,
            rejestr_regul.FS_STAWKA,
            rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
        }, (
            f"rok {rok} uznany za dostępny, ale rejestr nie zna na niego "
            f"reguł: {', '.join(braki)}"
        )
