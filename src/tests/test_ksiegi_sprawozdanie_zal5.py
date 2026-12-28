"""Załącznik nr 5 w układzie wariantu porównawczego: rok poprzedni, pozycje
zerowe i wiersze „w tym" (art. 47 ust. 1, art. 50 ust. 3, B.V i B.VI).

Scenariusz jest mały i policzony ręcznie. Rok 2026 (zamknięty) ma sprzedaż
1 000 zł netto, usługę obcą 400 zł, wynagrodzenia 2 000 zł i podatek 150 zł,
czyli wynik −1 550 zł. Rok 2027 ma amortyzację 300 zł, wynagrodzenia 2 000 zł,
ubezpieczenia 500 zł (z tego 300 zł na analityce emerytalnej 405.EMER),
wartość sprzedanych towarów 500 zł (konto 730) i podatek 150 zł oraz
pozostałe koszty 80 zł, czyli wynik −3 530 zł.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi import eksport as ksiegi_eksport
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START_2026 = date(2026, 1, 1)
_KONIEC_2026 = date(2026, 12, 31)
_START_2027 = date(2027, 1, 1)
_KONIEC_2027 = date(2027, 12, 31)


def cfg_spolki(tmp_path: Path):
    """Konfiguracja spółki z fixtur: `tmp_path / "spolka"`, tę samą ścieżkę co `_zaloz`."""
    return core_config.wczytaj(sciezka_config=tmp_path / "spolka" / "config.toml")


def _zaloz(tmp_path: Path, konto_emerytalne: str | None):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START_2026,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START_2026, data_do=_KONIEC_2026
    )
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START_2027, data_do=_KONIEC_2027
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START_2026)
    for analityka in ("405.EMER", "405.INNE"):
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=analityka,
            nazwa=f"Analityka {analityka}",
            rodzaj="wynikowe",
            typ_salda="Wn",
            obowiazuje_od=_START_2026,
        )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START_2026,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
        konto_emerytalne=konto_emerytalne,
    )
    uslugi_ksiegi.ustal_osobe_ksiag(conn, kontekst=kontekst, nazwa="Anna Testowa", od=_START_2026)
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_2026,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="130", strona="Wn", kwota=Decimal("5000.00")
            ),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="800", strona="Ma", kwota=Decimal("5000.00")
            ),
        ],
    )
    # Załącznik nr 5 wymaga zatrudnienia do progów; bez kartoteki płac (brak umów o pracę)
    # sprawozdanie bierze je z oświadczenia, a bez oświadczenia odmawia.
    for okres in (okres_2026, okres_2027):
        uslugi_ksiegi.zapisz_zatrudnienie(
            conn,
            kontekst=kontekst,
            okres_id=okres,
            zatrudnienie=Decimal("3"),
            oswiadczyl="Testowy Kierownik",
            dzien=date(2027, 1, 20),
        )
    return conn, kontekst, okres_2026, okres_2027


def _dekret(conn, kontekst, dzien: date, opis: str, pozycje) -> None:
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=dzien,
        data_zaksiegowania=dzien,
        opis=opis,
        pozycje=[PozycjaDekretu(konto_numer=k, strona=s, kwota=Decimal(q)) for k, s, q in pozycje],
    )


def _ksieguj_2026(conn, kontekst) -> None:
    _dekret(conn, kontekst, date(2026, 3, 10), "Sprzedaż 2026", [
        ("200", "Wn", "1230.00"), ("700", "Ma", "1000.00"), ("221", "Ma", "230.00"),
    ])
    _dekret(conn, kontekst, date(2026, 4, 5), "Usługa obca 2026", [
        ("402", "Wn", "400.00"), ("222", "Wn", "92.00"), ("210", "Ma", "492.00"),
    ])
    _dekret(conn, kontekst, date(2026, 5, 20), "Wpłata odbiorcy 2026", [
        ("130", "Wn", "1230.00"), ("200", "Ma", "1230.00"),
    ])
    _dekret(conn, kontekst, date(2026, 6, 30), "Wynagrodzenia 2026", [
        ("404", "Wn", "2000.00"), ("130", "Ma", "2000.00"),
    ])
    _dekret(conn, kontekst, date(2026, 6, 30), "Podatek lokalny 2026", [
        ("403", "Wn", "150.00"), ("130", "Ma", "150.00"),
    ])


def _ksieguj_2027(conn, kontekst, *, z_emerytalnym: bool = True) -> None:
    _dekret(conn, kontekst, date(2027, 2, 10), "Amortyzacja 2027", [
        ("400", "Wn", "300.00"), ("130", "Ma", "300.00"),
    ])
    _dekret(conn, kontekst, date(2027, 3, 10), "Wynagrodzenia 2027", [
        ("404", "Wn", "2000.00"), ("130", "Ma", "2000.00"),
    ])
    if z_emerytalnym:
        zus = [
            ("405.EMER", "Wn", "300.00"), ("405.INNE", "Wn", "200.00"),
            ("130", "Ma", "500.00"),
        ]
    else:
        zus = [("405", "Wn", "500.00"), ("130", "Ma", "500.00")]
    _dekret(conn, kontekst, date(2027, 4, 10), "ZUS 2027", zus)
    _dekret(conn, kontekst, date(2027, 5, 10), "Sprzedaż towarów 2027", [
        ("730", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])
    _dekret(conn, kontekst, date(2027, 6, 30), "Podatki i pozostałe 2027", [
        ("403", "Wn", "150.00"), ("409", "Wn", "80.00"), ("130", "Ma", "230.00"),
    ])


@pytest.fixture
def spolka(tmp_path: Path):
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, "405.EMER")
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst)
    yield conn, okres_2026, okres_2027
    conn.close()


def _rzis(sprawozdanie) -> dict[str, object]:
    return {w.pozycja: w for w in sprawozdanie.rzis}


def test_rok_poprzedni_i_wiersze_w_tym(spolka, tmp_path: Path) -> None:
    """Każda kwota roku bieżącego i poprzedniego ma właściwy wiersz.

    B.V: 500 zł na 405, z tego 300 zł na 405.EMER (wiersz „w tym").
    B.VI: 403 + 409 + 730 = 150 + 80 + 500 = 730 zł; 730 zł w tym jest
    wartością sprzedanych towarów 500 zł. Rok poprzedni B.VI: 150 zł.
    """
    conn, _, okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)

    assert sprawozdanie.okres_poprzedni is not None
    assert sprawozdanie.okres_poprzedni.nazwa == "2026"
    rzis = _rzis(sprawozdanie)

    assert rzis["B.I"].kwota == Decimal("300.00")
    assert rzis["B.I"].kwota_poprzedni == Decimal("0")
    assert rzis["B.IV"].kwota == Decimal("2000.00")
    assert rzis["B.IV"].kwota_poprzedni == Decimal("2000.00")
    assert rzis["B.V"].kwota == Decimal("500.00")
    assert rzis["B.V w tym"].tytul == "w tym: emerytalne"
    assert rzis["B.V w tym"].kwota == Decimal("300.00")
    assert rzis["B.VI"].kwota == Decimal("730.00")
    assert rzis["B.VI"].kwota_poprzedni == Decimal("150.00")
    assert rzis["B.VI w tym"].kwota == Decimal("500.00")
    assert rzis["B.VI w tym"].kwota_poprzedni == Decimal("0")

    # Wiersz „w tym" stoi za swoją pozycją nadrzędną.
    kolejnosc = [w.pozycja for w in sprawozdanie.rzis]
    assert kolejnosc.index("B.V w tym") == kolejnosc.index("B.V") + 1
    assert kolejnosc.index("B.VI w tym") == kolejnosc.index("B.VI") + 1

    # Wynik netto: 2027 −3 530 zł (300 + 2000 + 500 + 730 w B.VI), rok
    # poprzedni −1 550 zł (1 000 przychodu minus 2 550 kosztów).
    assert sprawozdanie.wynik_netto == Decimal("-3530.00")
    assert sprawozdanie.wynik_z_sald == Decimal("-3530.00")
    assert sprawozdanie.kontrole_poprzedniego is not None
    assert sprawozdanie.kontrole_poprzedniego.wynik_netto == Decimal("-1550.00")
    sprawozdanie.sprawdz()


def test_pozycja_zerowa_w_obu_latach_znika_a_w_jednym_zostaje(spolka, tmp_path: Path) -> None:
    """Art. 50 ust. 3: znika tylko pozycja zerowa w obu kolumnach.

    A.I (przychody netto) ma 0 zł w 2027, ale 1 000 zł w 2026, więc
    zostaje. B.II (zużycie materiałów) jest zerem w obu latach, więc go
    nie ma.
    """
    conn, _, okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    rzis = _rzis(sprawozdanie)

    assert "B.II" not in rzis
    assert rzis["A.I"].kwota == Decimal("0")
    assert rzis["A.I"].kwota_poprzedni == Decimal("1000.00")
    assert rzis["B.III"].kwota == Decimal("0")
    assert rzis["B.III"].kwota_poprzedni == Decimal("400.00")


def test_pierwszy_okres_ksiag_nie_ma_roku_poprzedniego(spolka, tmp_path: Path) -> None:
    """Pierwszy okres nie ma roku porównawczego: kolumny nie ma (None),
    a zero w jedynym roku znika."""
    conn, okres_2026, _ = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)

    assert sprawozdanie.okres_poprzedni is None
    assert sprawozdanie.kontrole_poprzedniego is None
    assert all(w.kwota_poprzedni is None for w in sprawozdanie.rzis)
    assert all(w.kwota_poprzedni is None for w in sprawozdanie.pasywa)
    assert all(w.kwota != 0 for w in sprawozdanie.rzis)


def test_otwarta_zaliczka_wchodzi_do_pasywow_b_iii(tmp_path: Path) -> None:
    """Zaliczka otrzymana na dostawę (konto 201, saldo Ma) idzie do pasywów B.III.

    Ręcznie: rok 2026 jak w scenariuszu u góry, plus zaliczka 615 zł z 15.12.2026 (Wn 130 / Ma 201),
    dostawa jeszcze nie była. Pasywa B.III 2026: VAT należny 221 = 230 zł, zobowiązania wobec dostawców
    210 = 492 zł, zaliczka 201 = 615 zł, razem 1 337 zł. Przed poprawką sprawozdanie odmawiało
    `ksiegi.sprawozdanie_niepelne`, bo konto 201 nie miało żadnej pozycji w mapowaniu."""
    conn, kontekst, okres_2026, _ = _zaloz(tmp_path, "405.EMER")
    try:
        _ksieguj_2026(conn, kontekst)
        _dekret(conn, kontekst, date(2026, 12, 15), "Zaliczka otrzymana 2026", [
            ("130", "Wn", "615.00"), ("201", "Ma", "615.00"),
        ])
        uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
        sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    finally:
        conn.close()

    pasywa = {w.pozycja: w for w in sprawozdanie.pasywa}
    assert pasywa["B.III"].kwota == Decimal("1337.00")
    sprawozdanie.sprawdz()


def test_konto_405_bez_analityki_emerytalnej_jest_odmowa(tmp_path: Path) -> None:
    """Kwota na koncie 405 bez wskazanej analityki nie ma gdzie trafić w
    wierszu „w tym", więc sprawozdanie odmawia zamiast wpisać zero."""
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, None)
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst, z_emerytalnym=False)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert blad.value.kod == "ksiegi.brak_analityki_emerytalnej"
    assert "405" in str(blad.value)
    conn.close()


def test_kwota_na_samym_405_przy_polityce_jest_odmowa(tmp_path: Path) -> None:
    """Polityka wskazuje 405.EMER, ale kwota 500 zł leży na samym 405: nie wiadomo, która jej część to składka,
    więc wiersz „w tym: emerytalne” nie ma czym się wypełnić. Sprawozdanie odmawia."""
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, "405.EMER")
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _dekret(conn, kontekst, date(2027, 4, 10), "ZUS 2027 bez analityki", [
        ("405", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "405.EMER" in str(blad.value)
    # Kwota 500,00 zł leży na samym 405; z listy płac nic nie pochodzi, więc komunikat nie mówi „spoza listy płac”.
    assert "500,00 zł" in str(blad.value)
    assert "spoza listy" not in str(blad.value)
    conn.close()


def test_405_na_innej_analityce_bez_skladki_daje_sprawozdanie_bez_wiersza_w_tym(tmp_path: Path) -> None:
    """Badania i szkolenia BHP księgowane na 405.BHP (500 zł), bez składki na analityce emerytalnej 405.EMER.

    Ręcznie: B.V = 500,00 zł, „w tym: emerytalne” = 0 zł. Zero w obu kolumnach znika (art. 50 ust. 3), więc
    wiersza nie ma, a sprawozdanie się wydaje. Przed poprawką odmawiało `ksiegi.sprawozdanie_niepelne`,
    bo kwota B.V nie miała wiersza „w tym” z analityki emerytalnej, choć nie leżała na samym 405."""
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, "405.EMER")
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst,
        numer="405.BHP",
        nazwa="Badania i szkolenia BHP",
        rodzaj="wynikowe",
        typ_salda="Wn",
        obowiazuje_od=_START_2026,
    )
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _dekret(conn, kontekst, date(2027, 4, 10), "Badania BHP 2027", [
        ("405.BHP", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])

    try:
        sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    finally:
        conn.close()
    rzis = _rzis(sprawozdanie)
    assert rzis["B.V"].kwota == Decimal("500.00")
    assert "B.V w tym" not in rzis
    sprawozdanie.sprawdz()


def test_konto_wlasne_jak_130_z_wierszem_w_tym_liczy_sie_w_obu_latach(tmp_path: Path) -> None:
    """Konto własne 132 (rachunek walutowy) przypisane jak 130, które ma wiersze „w tym”.

    Ręcznie: w 2026 na 132 wchodzi 500,00 zł (Wn), a 130 maleje o tę kwotę (Ma). Saldo 130 na koniec 2026:
    5 000 + 1 230 − 2 000 − 150 − 500 = 3 580 zł; razem z 132 B.III 2026 = 4 080 zł. W 2027 nie ma ruchu na 132,
    a 130 = 3 580 − 300 − 2 000 − 500 − 500 − 230 = 50 zł; razem B.III 2027 = 550 zł. Kwota 132 idzie do B.III
    i do obu wierszy „w tym” (B.III.A i B.III.A.1) w obu kolumnach. Przed poprawką przypisanie odmawiało,
    bo 130 ma wiersz „w tym”."""
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, "405.EMER")
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst,
        numer="132",
        nazwa="Rachunek walutowy",
        rodzaj="bilansowe",
        typ_salda="Wn",
        obowiazuje_od=_START_2026,
    )
    _ksieguj_2026(conn, kontekst)
    _dekret(conn, kontekst, date(2026, 11, 20), "Przelew na rachunek walutowy 2026", [
        ("132", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst)
    uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=kontekst, numer="132", jak="130")

    try:
        sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    finally:
        conn.close()
    aktywa = {w.pozycja: w for w in sprawozdanie.aktywa}
    assert aktywa["B.III"].kwota == Decimal("550.00")
    assert aktywa["B.III"].kwota_poprzedni == Decimal("4080.00")
    for oznaczenie in ("B.III.A w tym", "B.III.A.1 w tym"):
        assert aktywa[oznaczenie].kwota == Decimal("550.00")
        assert aktywa[oznaczenie].kwota_poprzedni == Decimal("4080.00")
    sprawozdanie.sprawdz()


def test_wskazanie_analityki_jest_zapisane_w_polityce(spolka) -> None:
    conn, _, _ = spolka
    polityka = ksiegi_polityka.obowiazujaca(conn, _KONIEC_2027)
    assert polityka.konto_emerytalne == "405.EMER"


@pytest.mark.parametrize("zle", ["405", "404.EMER", "405."])
def test_konto_emerytalne_musi_byc_analityka_405(tmp_path: Path, zle: str) -> None:
    """Samo konto 405 albo cudze konto nie wskazuje części emerytalnej. Zmiana wchodzi od 1.01.2028 (okres 2028
    zaczyna się tego dnia), więc odmowę daje sprawdzenie analityki, a nie data okresu. Bez sprawdzenia analityki
    „405” przeszłoby, a „405.” trafiłoby w błąd braku w planie kont, nie w tę odmowę."""
    conn, kontekst, _, _ = _zaloz(tmp_path, None)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31)
    )
    with pytest.raises(ValueError, match="nie jest analityką konta 405"):
        uslugi_ksiegi.ustal_polityke_rachunkowosci(
            conn,
            kontekst=kontekst,
            obowiazuje_od=date(2028, 1, 1),
            uchwala_data=date(2027, 12, 15),
            uchwala_oznaczenie="Uchwała nr 2/2027",
            zalacznik_sprawozdania="5",
            wariant_rzis="porownawczy",
            odroczony_podatek="pominiety",
            amortyzacja_bilansowa="wlasna",
            prog_istotnosci_rmk=Decimal("500.00"),
            leasing="podatkowy",
            rachunek_przeplywow="pominiety",
            konto_emerytalne=zle,
        )
    conn.close()


def test_csv_ma_kolumne_roku_poprzedniego(spolka, tmp_path: Path) -> None:
    """Wydruk CSV niesie rok poprzedni obok roku bieżącego, a brak roku
    poprzedniego to pusta komórka, nie zero."""
    conn, _, okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    wiersze = list(csv.reader(io.StringIO(
        ksiegi_eksport.sprawozdanie_csv(sprawozdanie).decode("utf-8")
    )))

    assert wiersze[0] == ["czesc", "pozycja", "tytul", "kwota", "kwota_poprzedni"]
    wym = next(w for w in wiersze if w[0] == "rzis" and w[1] == "B.V w tym")
    assert wym[3:] == ["300.00", "0.00"]
    wynik = next(w for w in wiersze if w[0] == "rzis" and w[1] == "WYNIK")
    assert wynik[3:] == ["-3530.00", "-1550.00"]


def _dekrety_wtym_2027(conn, kontekst) -> None:
    """Dekrety 2027 dla wierszy „w tym" bilansu. Stan narastający na koniec 2027 (ręcznie):
    130 Wn 550 (5 000 + 4 080 z 2026 − 3 530 z 2027), potem −1 000 −400 +800 +1 500 = 1 450;
    010 Wn 1 000, 080 Wn 400, 070 Ma 200; 200 Wn 600; 201 Ma 800; 139 Ma 1 500;
    210 Ma 792 (492 z 2026 + 300)."""
    _dekret(conn, kontekst, date(2027, 8, 1), "Środki trwałe", [
        ("010", "Wn", "1000.00"), ("130", "Ma", "1000.00"),
    ])
    _dekret(conn, kontekst, date(2027, 8, 2), "Środki trwałe w budowie", [
        ("080", "Wn", "400.00"), ("130", "Ma", "400.00"),
    ])
    _dekret(conn, kontekst, date(2027, 8, 3), "Umorzenie", [
        ("400", "Wn", "200.00"), ("070", "Ma", "200.00"),
    ])
    _dekret(conn, kontekst, date(2027, 8, 4), "Sprzedaż na należność", [
        ("200", "Wn", "600.00"), ("700", "Ma", "600.00"),
    ])
    _dekret(conn, kontekst, date(2027, 8, 5), "Zaliczka odbiorcy", [
        ("130", "Wn", "800.00"), ("201", "Ma", "800.00"),
    ])
    _dekret(conn, kontekst, date(2027, 8, 6), "Kredyt długoterminowy", [
        ("130", "Wn", "1500.00"), ("139", "Ma", "1500.00"),
    ])
    _dekret(conn, kontekst, date(2027, 8, 7), "Usługa obca na fakturę", [
        ("402", "Wn", "300.00"), ("210", "Ma", "300.00"),
    ])


def test_wiersze_wtym_bilansu_maja_kwoty_z_kont(spolka, tmp_path: Path) -> None:
    """Załącznik nr 5 pyta o „w tym” przy środkach trwałych, należnościach i zobowiązaniach z dostaw,
    środkach pieniężnych i kredytach. Ręcznie: A.II 1 000 − 200 + 400 = 1 200, w tym 800 (010 i 070)
    i 400 (080); B.II 600 (200) + 92 (222, z 2026 nieruszane) = 692; B.III 1 450 (kasa i rachunki).
    Pasywa B.II 1 500 (139). B.III 1 822 = 201 (800) + 210 (792) + 221 (230), w tym 792 dostawcy.
    Aktywa razem 3 342 zł = 1 200 + 692 + 1 450."""
    conn, _, okres_2027 = spolka
    _dekrety_wtym_2027(conn, kontekst_testowy("wiersze w tym"))
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    aktywa = {w.pozycja: w.kwota for w in spr.aktywa}
    pasywa = {w.pozycja: w.kwota for w in spr.pasywa}

    assert aktywa["A.II"] == Decimal("1200.00")
    assert aktywa["A.II.1 w tym"] == Decimal("800.00")
    assert aktywa["A.II.2 w tym"] == Decimal("400.00")
    assert aktywa["B.II.A w tym"] == Decimal("600.00")
    assert aktywa["B.III.A w tym"] == Decimal("1450.00")
    assert aktywa["B.III.A.1 w tym"] == Decimal("1450.00")
    assert pasywa["B.II w tym"] == Decimal("1500.00")
    assert pasywa["B.III"] == Decimal("1822.00")
    assert pasywa["B.III.B w tym"] == Decimal("792.00")
    # Wiersz „w tym" nie wchodzi drugi raz do sumy aktywów ani pasywów.
    assert spr.suma_aktywow == Decimal("3342.00")
    assert spr.suma_pasywow == Decimal("3342.00")
    spr.sprawdz()


def test_konto_201_zaliczki_ma_pozycje_w_pasywach(spolka, tmp_path: Path) -> None:
    """Konto 201 (zaliczki otrzymane) ma saldo Ma 800 zł. Bez pozycji w mapowaniu sprawozdanie odmawia
    (`ksiegi.sprawozdanie_niepelne`); z pozycją 201 wchodzi do B.III pasywów."""
    conn, _, okres_2027 = spolka
    _dekrety_wtym_2027(conn, kontekst_testowy("zaliczka"))
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert spr.zgadza_sie
    assert any(w.pozycja == "B.III" and w.kwota == Decimal("1822.00") for w in spr.pasywa)


def test_konto_wzorcowe_ma_pozycje_w_mapowaniu() -> None:
    """Każde konto bilansowe i wynikowe z planu wzorcowego i z migracji (INSERT INTO konto) ma pozycję
    w pliku mapowania (zał. 5), bo konto bez pozycji zatrzymuje sprawozdanie. Konta pozabilansowe
    z tej kontroli są wyłączone."""
    from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie

    plan = Path(__file__).parents[1] / "eliczydlo" / "ksiegi" / "plan_kont_wzorcowy.csv"
    with plan.open(encoding="utf-8", newline="") as f:
        rodzaj = {w["numer"]: w["rodzaj"] for w in csv.DictReader(f)}
    # Migracja dopisuje konto jako `SELECT 'numer', 'nazwa', zespol, 'rodzaj', ...` (np. 0092: konto 201).
    z_migracji: dict[str, str] = {}
    for sql in (Path(__file__).parents[1] / "eliczydlo" / "core" / "migrations").glob("*.sql"):
        tekst = sql.read_text(encoding="utf-8")
        if "INSERT INTO konto" in tekst:
            z_migracji.update(re.findall(r"SELECT '(\d+)', '[^']*', \d+, '(\w+)'", tekst))
    assert z_migracji, "skaner nie znalazł kont w migracjach"
    for numer, rodzaj_migracji in z_migracji.items():
        rodzaj.setdefault(numer, rodzaj_migracji)
    w_mapowaniu = {k for r in ksiegi_sprawozdanie.wczytaj_mapowanie() for k in r.konta}
    brak = sorted(k for k, r in rodzaj.items() if r in ("bilansowe", "wynikowe") and k not in w_mapowaniu)
    assert brak == []


def test_wiersze_wtym_istnieja_tylko_z_kwota(spolka, tmp_path: Path) -> None:
    """Konsystencja mapowania: wiersz „w tym" istnieje wtedy i tylko wtedy, gdy jego konto ma kwotę."""
    conn, _, okres_2027 = spolka
    _dekrety_wtym_2027(conn, kontekst_testowy("w tym"))
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    oznaczenia = {w.pozycja for w in spr.aktywa + spr.pasywa}
    assert {"A.II.1 w tym", "A.II.2 w tym", "B.II.A w tym", "B.III.A w tym"} <= oznaczenia
    # Dostawcy z 2026 i 2027 to 792, a 138 nie ma salda, więc wiersz kredytów krótkoterminowych znika.
    assert "B.III w tym" not in oznaczenia


def test_skladka_emerytalna_bez_analityki_to_odmowa_sprawozdania(tmp_path: Path) -> None:
    """Polityka wskazuje 405.EMER, a składka 500 zł leży na samym 405 bez analityki. Nie wiadomo, która jej część
    jest składką, więc sprawozdanie odmawia zamiast podać zero w wierszu „w tym: emerytalne”."""
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, "405.EMER")
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst, z_emerytalnym=False)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "405.EMER" in str(blad.value)
    conn.close()


def test_dekret_listy_wysyla_skladke_emerytalna_na_analityke() -> None:
    """Lista z brutto 1 000 zł: składka emerytalna płatnika 300 zł, pozostałe składki płatnika 67 zł
    (rentowe 50, wypadkowe 10, FP 5, FGŚP 2), zdrowotna i składki ubezpieczonego zero, netto 1 000 zł.
    Z analityką 405.EMER: Wn 404 1 000, Wn 405.EMER 300, Wn 405 67 = 1 367; Ma 230 1 000, Ma 225 367.
    Bez analityki całe 367 zł na 405."""
    from eliczydlo.place.lista import PozycjaListy
    from eliczydlo.uslugi import place

    # Prawdziwa `PozycjaListy`, a nie atrapa: `_pozycje_dekretu` czyta też pola, których atrapa nie ma (np. `natura`).
    # Wszystkie pola bez wartości domyślnej są podane; te, których dekret nie czyta, są zerowe.
    zero = Decimal("0")
    pozycja = PozycjaListy(
        id=1, lista_plac_id=1, umowa_id=1,
        brutto=Decimal("1000"), podstawa_spoeczna=zero, podstawa_er=zero,
        emerytalne_ubezpieczonego=zero, rentowe_ubezpieczonego=zero, chorobowe_ubezpieczonego=zero,
        podstawa_zdrowotnej=zero, zdrowotna=zero, kup=zero, podstawa_pit=zero, zaliczka=zero,
        netto=Decimal("1000"),
        emerytalne_platnika=Decimal("300"), rentowe_platnika=Decimal("50"), wypadkowe_platnika=Decimal("10"),
        fp_fs=Decimal("5"), fgsp=Decimal("2"), fep=zero, koszt_pracodawcy=Decimal("1367"),
        zasilek_platnika=zero, zwolniony_art21=zero, zwolniony_152_154=zero,
        zwolniony_zasilek_148=zero, zwolniony_zasilek_152_154=zero,
        natura=zero, autorskie=zero, kup_autorski=zero,
        ppk_pracodawcy=zero, ppk_uczestnika=zero, ppk_przychod=zero, kod_tytulu=None,
    )

    dekret = place._pozycje_dekretu([pozycja], konto_emerytalne="405.EMER")
    kwoty = {(d.konto_numer, d.strona): d.kwota for d in dekret}
    assert kwoty[("405.EMER", "Wn")] == Decimal("300")
    assert kwoty[("405", "Wn")] == Decimal("67")
    assert kwoty[("225", "Ma")] == Decimal("367")
    assert sum(d.kwota for d in dekret if d.strona == "Wn") == sum(d.kwota for d in dekret if d.strona == "Ma")

    # Bez analityki składka emerytalna i reszta składek płatnika idą osobnymi wierszami na 405. Są dwa wiersze
    # Wn 405, więc słownik po (konto, strona) zostawiałby tylko ostatni: sumujemy wszystkie wiersze 405 Wn.
    bez = [(d.konto_numer, d.strona, d.kwota) for d in place._pozycje_dekretu([pozycja])]
    assert ("405.EMER", "Wn") not in {(konto, strona) for konto, strona, _ in bez}
    assert sum(kwota for konto, strona, kwota in bez if (konto, strona) == ("405", "Wn")) == Decimal("367")


def test_odpis_i_naleznosc_kapitalu_maja_wlasne_pozycje(tmp_path: Path) -> None:
    """Zaliczka na dywidendę w ciągu roku idzie na 821 (A.VII, wielkość ujemna), a należna wpłata na kapitał
    na 246 (C aktywów). Ręcznie, rok 2026: bilans otwarcia 130 Wn 5 000 i 800 Ma 5 000; 246 Wn 1 000 i 800 Ma 1 000;
    821 Wn 500 i 130 Ma 500; 130 Wn 300 i 820 Ma 300; 130 Wn 200 i 700 Ma 200.
    Saldo 130 = 5 000 − 500 + 300 + 200 = 5 000 (B.III). Aktywa = 5 000 + 1 000 (C) = 6 000.
    Pasywa: A.I (800) 6 000, A.V (820 Ma) +300, A.VI wynik +200, A.VII (821 Wn) −500; razem 6 000.
    Wynik netto stoi przed odpisami z zysku, bo A.VII jest za A.VI w załączniku."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _dekret(conn, kontekst, date(2026, 3, 1), "Należna wpłata na kapitał", [
        ("246", "Wn", "1000.00"), ("800", "Ma", "1000.00"),
    ])
    _dekret(conn, kontekst, date(2026, 3, 5), "Zaliczka na dywidendę", [
        ("821", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])
    _dekret(conn, kontekst, date(2026, 3, 10), "Zysk z lat ubiegłych", [
        ("130", "Wn", "300.00"), ("820", "Ma", "300.00"),
    ])
    _dekret(conn, kontekst, date(2026, 3, 15), "Sprzedaż", [
        ("130", "Wn", "200.00"), ("700", "Ma", "200.00"),
    ])
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    aktywa = {w.pozycja: w.kwota for w in spr.aktywa}
    pasywa = {w.pozycja: w.kwota for w in spr.pasywa}

    assert [w.pozycja for w in spr.pasywa] == ["A.I", "A.V", "A.VI", "A.VII"]
    assert aktywa["B.III"] == Decimal("5000.00")
    assert aktywa["C"] == Decimal("1000.00")
    assert pasywa["A.I"] == Decimal("6000.00")
    assert pasywa["A.V"] == Decimal("300.00")
    assert pasywa["A.VI"] == Decimal("200.00")
    assert pasywa["A.VII"] == Decimal("-500.00")
    assert spr.suma_aktywow == Decimal("6000.00")
    assert spr.suma_pasywow == Decimal("6000.00")
    spr.sprawdz()
    conn.close()


def _wlasne_konto_o_numerze_wzorcowym(conn, numer: str, nazwa: str) -> None:
    """Konto założone przez jednostkę pod numerem, który plan wzorcowy ma dla innego znaczenia. Migracja
    (np. 0355) nie zastępuje istniejącego konta, więc ma ono własną nazwę. Symulacja: zmiana nazwy wiersza."""
    conn.execute("UPDATE konto SET nazwa = ? WHERE numer = ?", (nazwa, numer))
    conn.commit()


def test_konto_wlasne_o_zajetym_numerze_bez_wskazania_odmawia(tmp_path: Path) -> None:
    """Konto 246 „Pożyczki dla pracowników” z pożyczką 1 000 zł. Plik mapuje numer 246 na należne wpłaty na
    kapitał (C aktywów). Bez wskazania program nie przejmuje konta po cichu: odmawia i podaje, jak je wskazać.
    Bez poprawki pożyczka 1 000 zł weszłaby do C i sprawozdanie zgodziłoby się z błędną pozycją."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _wlasne_konto_o_numerze_wzorcowym(conn, "246", "Pożyczki dla pracowników")
    _dekret(conn, kontekst, date(2026, 3, 1), "Pożyczka pracownikowi", [
        ("246", "Wn", "1000.00"), ("800", "Ma", "1000.00"),
    ])
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert blad.value.kod == "ksiegi.numer_zajety"
    assert "ksiegi konto sprawozdanie --numer 246 --jak <konto wzorcowe tej pozycji>" in str(blad.value)
    assert "--jak 246" in str(blad.value)
    conn.close()


@pytest.mark.parametrize(
    "jak, pozycja, pozostala",
    [("245", "B.II", "C"), ("246", "C", "B.II")],
)
def test_konto_wlasne_z_zajetym_numerem_idzie_tylko_na_wskazana_pozycje(
    tmp_path: Path, jak: str, pozycja: str, pozostala: str
) -> None:
    """Konto 246 „Pożyczki dla pracowników” wskazane `jak 245` idzie do B.II (należności, Wn), a `jak 246` zostaje
    w C, bo jednostka wskazuje, że to jej należna wpłata. Ręcznie: 130 Wn 5 000 (B.III); 246 Wn 1 000 i 800 Ma 1 000.
    Aktywa = 5 000 + 1 000 = 6 000 = pasywa A.I 6 000. Numer 246 nie wchodzi do pozycji z pliku drugi raz.
    Bez poprawki `przypisz_konto` odmawia, bo numer jest w pliku."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _wlasne_konto_o_numerze_wzorcowym(conn, "246", "Pożyczki dla pracowników")
    _dekret(conn, kontekst, date(2026, 3, 1), "Pożyczka pracownikowi", [
        ("246", "Wn", "1000.00"), ("800", "Ma", "1000.00"),
    ])
    uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=kontekst, numer="246", jak=jak)
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    aktywa = {w.pozycja: w.kwota for w in spr.aktywa}
    assert aktywa[pozycja] == Decimal("1000.00")
    assert aktywa.get(pozostala, Decimal("0")) == Decimal("0")
    assert aktywa["B.III"] == Decimal("5000.00")
    assert spr.suma_aktywow == Decimal("6000.00")
    assert spr.suma_pasywow == Decimal("6000.00")
    spr.sprawdz()
    conn.close()


def test_konto_wlasne_821_bez_wskazania_odmawia_a_ze_wskazaniem_jest_w_a_vii(tmp_path: Path) -> None:
    """Konto 821 „Zaliczka własna” z wypłatą 500 zł. Bez wskazania odmowa. Ze wskazaniem `jak 821` ta sama
    pozycja co konto wzorcowe: A.VII = −500, bilans 4 500 = 4 500 (A.I 5 000 − 500). Ręcznie: 130 Wn 5 000,
    800 Ma 5 000, 821 Wn 500 i 130 Ma 500."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _wlasne_konto_o_numerze_wzorcowym(conn, "821", "Zaliczka własna")
    _dekret(conn, kontekst, date(2026, 3, 5), "Wypłata zaliczki", [
        ("821", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert blad.value.kod == "ksiegi.numer_zajety"

    uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=kontekst, numer="821", jak="821")
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    pasywa = {w.pozycja: w.kwota for w in spr.pasywa}
    assert pasywa["A.VII"] == Decimal("-500.00")
    assert pasywa["A.I"] == Decimal("5000.00")
    assert spr.suma_aktywow == Decimal("4500.00")
    assert spr.suma_pasywow == Decimal("4500.00")
    spr.sprawdz()
    conn.close()


@pytest.mark.parametrize("numer, pozycja, kwota", [("138", "B.III", "1500.00"), ("802", "A.IV", "700.00")])
def test_konto_wzorcowe_138_i_802_idzie_na_pozycje_bez_wskazania(
    tmp_path: Path, numer: str, pozycja: str, kwota: str
) -> None:
    """Konto 138 „Kredyty i pożyczki krótkoterminowe” i 802 „Pozostałe kapitały rezerwowe” z planu wzorcowego (ta sama
    nazwa co w zasiewie i migracji 0434) idą do swojej pozycji po numerze, bez wskazania. Ręcznie: 130 Wn = kwota, numer Ma
    = kwota; aktywa 5 000 + kwota = pasywa A.I 5 000 + pozycja z kwotą."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _dekret(conn, kontekst, date(2026, 3, 1), "Zobowiązanie wzorcowe", [
        ("130", "Wn", kwota), (numer, "Ma", kwota),
    ])
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    pasywa = {w.pozycja: w.kwota for w in spr.pasywa}
    assert pasywa[pozycja] == Decimal(kwota)
    assert spr.suma_aktywow == Decimal("5000.00") + Decimal(kwota)
    assert spr.suma_pasywow == spr.suma_aktywow
    spr.sprawdz()
    conn.close()


@pytest.mark.parametrize("numer, pozycja, kwota", [("138", "B.III", "1500.00"), ("802", "A.IV", "700.00")])
def test_konto_wlasne_138_i_802_o_innej_nazwie_odmawia_a_ze_wskazaniem_idzie_na_swoja_pozycje(
    tmp_path: Path, numer: str, pozycja: str, kwota: str
) -> None:
    """Konto własne o numerze 138 albo 802 i innej nazwie nie przejmuje pozycji po samym numerze: bez wskazania
    odmowa `ksiegi.numer_zajety`, a ze wskazaniem `jak <ten sam numer>` ta sama pozycja co konto wzorcowe. Ręcznie:
    130 Wn = kwota, numer Ma = kwota, a bilans zgadza się na 5 000 + kwota. Bez poprawki sprawozdanie przeszłoby
    po numerze i kwota trafiłaby do pozycji konta wzorcowego, które jednostka nie prowadziła."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _wlasne_konto_o_numerze_wzorcowym(conn, numer, "Konto własne jednostki")
    _dekret(conn, kontekst, date(2026, 3, 1), "Zobowiązanie własne", [
        ("130", "Wn", kwota), (numer, "Ma", kwota),
    ])
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert blad.value.kod == "ksiegi.numer_zajety"
    assert f"ksiegi konto sprawozdanie --numer {numer} --jak <konto wzorcowe tej pozycji>" in str(blad.value)

    uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=kontekst, numer=numer, jak=numer)
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    pasywa = {w.pozycja: w.kwota for w in spr.pasywa}
    assert pasywa[pozycja] == Decimal(kwota)
    assert spr.suma_aktywow == Decimal("5000.00") + Decimal(kwota)
    assert spr.suma_pasywow == spr.suma_aktywow
    spr.sprawdz()
    conn.close()


def test_pozabilansowe_konto_o_numerze_wzorcowym_nie_blokuje_sprawozdania(tmp_path: Path) -> None:
    """Konto 246 „Gwarancje otrzymane” jest pozabilansowe, a plik mapuje numer 246 na należe wpłaty na kapitał (C).
    Pozabilansowe nie wchodzi do bilansu ani RZiS, więc nie ma czego wskazywać i sprawozdanie się wydaje.
    Ręcznie: kapitał 130 Wn 5 000 = 800 Ma 5 000 (A.I 5 000, B.III 5 000). Gwarancja 246 Wn 50 000 = 091 Ma 50 000,
    oba pozabilansowe, więc aktywa 5 000 = pasywa 5 000. Przed poprawką odmowa `ksiegi.numer_zajety`."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _wlasne_konto_o_numerze_wzorcowym(conn, "246", "Gwarancje otrzymane")
    conn.execute("UPDATE konto SET rodzaj = 'pozabilansowe' WHERE numer = '246'")
    conn.commit()
    _dekret(conn, kontekst, date(2026, 3, 1), "Gwarancja otrzymana", [
        ("246", "Wn", "50000.00"), ("091", "Ma", "50000.00"),
    ])
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    assert spr.suma_aktywow == Decimal("5000.00")
    assert spr.suma_pasywow == Decimal("5000.00")
    spr.sprawdz()
    conn.close()


def test_wzorcowe_konto_nie_przenosi_sie_na_inna_pozycje(tmp_path: Path) -> None:
    """Konto 246 z planu wzorcowego (ta sama nazwa) ma już pozycję C. Wskazanie go na B.II odmawia."""
    conn, _kontekst, _okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.ustaw_konto_sprawozdania(conn, kontekst=_kontekst, numer="246", jak="245")
    assert blad.value.kod == "ksiegi.mapowanie_niepoprawne"
    conn.close()


def test_konto_139_ze_stara_nazwa_sporzadza_sprawozdanie(tmp_path: Path) -> None:
    """Konto 139 miało w planie wzorcowym nazwę „Kredyty bankowe”, a teraz ma „Kredyty i pożyczki długoterminowe”.
    Baza ze starym planem ma 139 pod starą nazwą. Nazwa nie rozstrzyga o numerach spoza 138, 246, 802 i 821, więc kredyt
    idzie do B.II pasywów po numerze i sprawozdanie się sporządza. Ręcznie: zakładanie spółki daje kapitał 5 000
    (130 Wn 5 000 = 800 Ma 5 000, A.I), a kredyt 130 Wn 1 500 = 139 Ma 1 500 (B.II). Aktywa B.III 6 500 = pasywa
    A.I 5 000 + B.II 1 500. Bez poprawki odmowa `ksiegi.numer_zajety`."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _wlasne_konto_o_numerze_wzorcowym(conn, "139", "Kredyty bankowe")
    _dekret(conn, kontekst, date(2026, 3, 6), "Kredyt długoterminowy", [
        ("130", "Wn", "1500.00"), ("139", "Ma", "1500.00"),
    ])
    spr = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    pasywa = {w.pozycja: w.kwota for w in spr.pasywa}
    assert pasywa["B.II"] == Decimal("1500.00")
    assert spr.suma_aktywow == Decimal("6500.00")
    assert spr.suma_pasywow == Decimal("6500.00")
    spr.sprawdz()
    conn.close()


# ---------------------------------------------------------------------
# Lista płac na 405 przy polityce z analityką emerytalną
# ---------------------------------------------------------------------

_PESEL_PRACOWNIKA = "90010100009"  # fikcyjny, cyfra kontrolna zgodna
_MIESIAC_LISTY = "2026-11"
_DATA_WYPLATY_LISTY = "2026-12-10"
_DZIS_LISTY = date(2026, 12, 9)


def _zaloz_z_lista_2026(tmp_path: Path, *, brutto: str, reczny_405: str | None = None):
    """Spółka jak `_zaloz`: lista płac jednego pracownika za 11/2026, zatwierdzona i zaksięgowana w okresie 2026,
    a dopiero potem zamknięcie 2026. Rok 2026 wybrany, bo rejestr reguł zna dla niego stawki FP i FGŚP
    (na 2027 r. program odmawia do ustawy budżetowej).

    Lista powstaje usługami płac (`zapisz_umowe_placowa`, `zapisz_stope_wypadkowa`, `utworz_liste_plac`,
    `dodaj_pozycje_listy_plac`, `zatwierdz_liste_plac`, `zaksieguj_liste_plac`), a nie wpisami do tabel.
    Ręcznych dekretów na 405 w tym układzie nie ma: testy dokładają je same.
    """
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _ksieguj_2026(conn, kontekst)

    cfg = cfg_spolki(tmp_path)
    kontekst_placowy = kontekst_testowy("płace")
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst_placowy,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_placowy,
        imie="Anna",
        nazwisko="Testowa",
        pesel=_PESEL_PRACOWNIKA,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        naleznosc_umowy_tekst=None,
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_placowy,
        miesiac_tekst=_MIESIAC_LISTY,
        data_wyplaty_tekst=_DATA_WYPLATY_LISTY,
        numer_tekst="11/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_placowy,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
        godziny_tekst=None,
        data_rachunku_tekst=None,
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst_placowy, lista_id=lista_id, dzisiaj=_DZIS_LISTY)
    uslugi_place.zaksieguj_liste_plac(cfg, conn, kontekst=kontekst_placowy, lista_id=lista_id)
    if reczny_405 is not None:
        # Ręczny zapis na samym 405 wchodzi przed zamknięciem, bo zamknięty okres nie przyjmuje dekretów.
        _dekret(conn, kontekst, date(2026, 12, 15), "ZUS ręczny na samym 405", [
            ("405", "Wn", reczny_405), ("130", "Ma", reczny_405),
        ])
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    return conn, kontekst, okres_2026, cfg


def test_lista_plac_na_405_daje_sprawozdanie_a_w_tym_to_skladka_emerytalna(tmp_path: Path) -> None:
    """Pracownik na umowie o pracę, brutto 6 000,00 zł, lista za 11/2026 zatwierdzona i zaksięgowana. Polityka
    wskazuje 405.EMER, więc składka emerytalna płatnika idzie na tę analitykę, a reszta składek płatnika (rentowe,
    wypadkowe, FP+FS, FGŚ) zostaje na samym 405.

    Ręcznie: emerytalna płatnika 9,76 % × 6 000,00 zł = 585,60 zł na 405.EMER, więc wiersz „w tym: emerytalne” ma
    585,60 zł. Kwota na samym 405 pochodzi z listy, nie z ręcznego dekretu, więc `ksiegi.sprawozdanie_niepelne` nie
    może zadziałać. Przed poprawką sprawozdanie odmawiało już dla samej listy, bo każda kwota na 405 bez analityki
    była odmową."""
    conn, _kontekst, okres_2026, cfg = _zaloz_z_lista_2026(tmp_path, brutto="6000,00")

    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2026)

    rzis = _rzis(sprawozdanie)
    assert rzis["B.V w tym"].tytul == "w tym: emerytalne"
    assert rzis["B.V w tym"].kwota == Decimal("585.60")
    sprawozdanie.sprawdz()
    conn.close()


def test_reczny_dekret_na_405_przy_liscie_nadal_odmawia(tmp_path: Path) -> None:
    """Ta sama lista co wyżej i ręczny dekret ZUS 100,00 zł na samym 405, bez przeksięgowania na analitykę.
    Na samym 405 leży kwota z listy (części rentowe, wypadkowe, FP+FS, FGŚ) plus 100,00 zł. Do „z listy” wchodzi
    tylko kwota z dekretu listy, czyli sama część z listy, bez 100,00 zł. Ręcznie: na samym 405 jest
    X + 100,00 zł, z listy X, więc X + 100,00 ≠ X i odmowa `ksiegi.sprawozdanie_niepelne` zostaje."""
    conn, kontekst, okres_2026, cfg = _zaloz_z_lista_2026(tmp_path, brutto="6000,00", reczny_405="100.00")

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2026)
    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "405.EMER" in str(blad.value) or "emerytaln" in str(blad.value)
    conn.close()


def test_zamkniecie_okresu_odmawia_przy_saldzie_na_analityce_innego_rodzaju(tmp_path: Path) -> None:
    """Publiczne `zamknij_okres` przy analityce 405.X o rodzaju bilansowe pod kontem wynikowym 405, na której stoi
    67,00 zł (Wn 405.X, Ma 130). Odmowa `ksiegi.rodzaj_analityki` idzie przed przeksięgowaniem wyniku, więc okres
    zostaje otwarty: nie ma wiersza w `zamkniecie_okresu` ani dekretu przeksięgowania wyniku (konto 860).
    Analitykę wstawiam wprost w tabeli, bo `dodaj_konto` sam odmawia analityki innego rodzaju."""
    conn, kontekst, okres_2026, _okres_2027 = _zaloz(tmp_path, "405.EMER")
    _ksieguj_2026(conn, kontekst)
    conn.execute(
        "INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, obowiazuje_od) "
        "VALUES ('405.X', 'Analityka bilansowa', 4, 'bilansowe', 'dwustronne', '405', '2026-01-01')"
    )
    conn.commit()
    _dekret(conn, kontekst, date(2026, 11, 20), "składki na analitykę bilansową", [
        ("405.X", "Wn", "67.00"), ("130", "Ma", "67.00"),
    ])

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)

    assert blad.value.kod == "ksiegi.rodzaj_analityki"
    assert "405.X" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zamkniecie_okresu WHERE okres_id = ?", (okres_2026,)).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM dekret WHERE opis LIKE '%przeksięgowanie%' OR opis LIKE '%wynik%'"
    ).fetchone()[0] == 0
    conn.close()
