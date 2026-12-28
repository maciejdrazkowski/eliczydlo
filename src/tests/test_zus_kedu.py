"""Plik KEDU 5.7 z deklaracją ZUS DRA i SHA-256 pliku
złożonego w rejestrze złożeń .

Wzorzec kwot: wydruk DRA 01 09/2026 z e-Płatnika 5.7 — podstawa
składki zdrowotnej 4806,00 zł, składka 432,54 zł (9 %), do zapłaty
(IX.02) 432,54 zł, kod 05 10 00, forma liniowa, dochód z 08-2026 0,00 zł.
Dane osobowe w teście i w fixture są zmyślone: PESEL z danych testowych
ZUS (44051401458, urodzony 1944-05-14, cyfra kontrolna poprawna), NIP
(1122003017, suma kontrolna poprawna) i imię z configu testowego. PESEL-u z wydruku
właściciela tu nie ma i być nie może."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.terminarz.model import najblizsze
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus import kedu
from eliczydlo.zus.kedu import RocznaSkladkaWlasciciela
from tests.conftest import XSD_DIR, kontekst_testowy, oznacz_podmiot, zasiej_ksiege_2025_z_nadplata
from tests.test_pit36l_xml import _config

FIXTURE = Path(__file__).parent / "fixtures" / "kedu" / "dra_2026-09_anonim.xml"
PESEL_TESTOWY = "44051401458"
DZIS = date(2026, 10, 30)
NS = {"k": kedu.PRZESTRZEN_NAZW}
#: SHA-256 bajtów b"abc" (FIPS 180-2, przykład B.1).
_SHA_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def _baza(
    tmp_path: Path,
    *,
    platnik: bool = True,
    kod_tytulu: str = "05 10 00",
    pesel: str = PESEL_TESTOWY,
    data_urodzenia: str = "1944-05-14",
    zakres: tuple[str, ...] = ("zdrowotne",),
    podstawa_deklarowana: str | None = None,
    podstawa_er_z_etatu: str | None = "5000.00",
    od: date = date(2026, 7, 14),
    forma_profilu: str | None = "liniowy",
):
    plik_config = _config(tmp_path)
    # Data urodzenia zgodna z PESEL-em testowym (DRA sprawdza zgodność).
    if data_urodzenia != "1990-01-01":
        plik_config.write_text(
            plik_config.read_text(encoding="utf-8").replace(
                'data_urodzenia = "1990-01-01"', f'data_urodzenia = "{data_urodzenia}"'
            ),
            encoding="utf-8",
        )
    # Start działalności = początek okresu właściciela; kwiecień roczny potrzebuje księgi od 2025 r.
    plik_config.write_text(
        plik_config.read_text(encoding="utf-8").replace(
            "data_rozpoczecia = 2026-07-14", f"data_rozpoczecia = {od.isoformat()}"
        ),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    # Bez profilu składka nie ma formy (odmowa `podatki.brak_profilu`); księga
    # od 2025 r. wymaga profilu obejmującego jej miesiące.
    if forma_profilu is not None:
        _profil(conn, forma_profilu, od=date(2025, 1, 1))
    if platnik:
        uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
            conn, imie="Jan", nazwisko="Testowy", pesel=pesel, rola="wlasciciel"
        )
        mzp = kod_tytulu.replace(" ", "")[:4] in podatki_ubezpieczenie.KODY_MZP
        podatki_ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=uid,
            kod_tytulu=kod_tytulu,
            obowiazuje_od=od,
            obowiazuje_do=None,
            podstawa_zdrowotnej="dochod",
            zakres_skladek=zakres,
            podstawa_deklarowana=None if mzp else podstawa_deklarowana,
        )
        if mzp and podstawa_deklarowana is not None:
            # Podstawa Małego ZUS Plus idzie na rok (migracja 0251). Testy liczą DRA za 2027 z dochodem
            # roku 2026, więc wpis jest na każdy rok od początku okresu do 2027.
            for rok in range(od.year, 2028):
                podatki_ubezpieczenie.zapisz_podstawe_mzp(
                    conn, ubezpieczony_id=uid, rok=rok, kwota=Decimal(podstawa_deklarowana)
                )
        if podstawa_er_z_etatu is not None:
            podatki_ubezpieczenie.zapisz_podstawe_etatu(
                conn,
                ubezpieczony_id=uid,
                miesiac_od=od.strftime("%Y-%m"),
                miesiac_do=None,
                kwota=Decimal(podstawa_er_z_etatu),
            )
    return plik_config, cfg, conn


def _sciezka(cfg, okres: str) -> Path:
    return cfg.sciezka("biezace") / okres[:4] / "zus" / f"{okres}-dra-01-kedu.xml"


def _pole(xml: bytes | etree._Element, xpath: str) -> str:
    korzen = etree.fromstring(xml) if isinstance(xml, bytes) else xml
    wynik = korzen.xpath(xpath, namespaces=NS)
    assert len(wynik) == 1, xpath
    return str(wynik[0].text)


def test_d1_kwoty_wzorca_wrzesien_2026(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Wersja programu w nagłówku KEDU: stała, żeby podbicie wersji nie
    # czerwieniło porównania z fixture.
    monkeypatch.setattr(uslugi_zus, "__version__", "0.1.0")
    _plik_config, cfg, conn = _baza(tmp_path)

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.sciezka == _sciezka(cfg, "2026-09")
    assert wynik.sciezka.read_bytes() == wynik.xml
    assert wynik.sha256 == hashlib.sha256(wynik.xml).hexdigest()
    assert (wynik.forma, wynik.dochod_podstawy, wynik.podstawa, wynik.skladka) == (
        "liniowy",
        Decimal("0.00"),
        Decimal("4806.00"),
        Decimal("432.54"),
    )
    x = wynik.xml
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:I/k:p2/k:p1") == "01"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:I/k:p2/k:p2") == "2026-09"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "432.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VI/k:p7") == "432.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "432.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p1") == "0510"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p2") == "0"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p3") == "0"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p5") == "4806.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p5") == "true"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p6") == "0.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p7") == "4806.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p8") == "432.54"
    # Składki społeczne zerowe (kod 05 10).
    for blok in ("IV", "V", "VII"):
        kwoty = etree.fromstring(x).xpath(f"/k:KEDU/k:ZUSDRA/k:{blok}/*", namespaces=NS)
        assert kwoty and {k.text for k in kwoty} == {"0.00"}, blok
    assert x == FIXTURE.read_bytes()


@pytest.mark.parametrize(
    ("kod_tytulu", "kod_dra"),
    [("05 10 00", "0510"), ("05 12 00", "0512")],
)
def test_d2_dra_pelny_zus_bez_zbiegu_wrzesien_2026(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kod_tytulu: str, kod_dra: str
):
    """Pełny ZUS bez zbiegu: 05 10 albo 05 12 (renta) z zadeklarowaną podstawą 5 652,00 zł
    (60% prognozy, art. 18 ust. 8 u.s.u.s.) i kodem, przy którym składki
    społeczne NIE są zerowe. Blok IV niesie pełne składki, blok X ich
    podstawy (X.02–X.04), zdrowotna liczona nadal z dochodu (max z 0 i
    podstawy minimalnej), a IX.02 = IV.37 + VI.07 + VII.03, nie sama
    zdrowotna. Mężczyzna ur. 1975-03-15 — przed progiem FP (art. 261)."""
    monkeypatch.setattr(uslugi_zus, "__version__", "0.1.0")
    _plik_config, cfg, conn = _baza(
        tmp_path,
        kod_tytulu=kod_tytulu,
        pesel="75031500005",
        data_urodzenia="1975-03-15",
        zakres=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
        podstawa_er_z_etatu=None,
    )

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    x = wynik.xml
    # Brak przychodu minus odliczone składki społeczne to strata, więc dochód
    # narastający wynosi 0; podstawa wymiaru spada na minimum (art. 81b ust. 2
    # ryczałtówki: dochód pomniejszony o składki społeczne, nie niższy niż
    # 60% prognozy), więc zdrowotna i tak wychodzi 432,54 zł.
    assert (wynik.forma, wynik.dochod_podstawy, wynik.podstawa, wynik.skladka) == (
        "liniowy",
        Decimal("0"),
        Decimal("4806.00"),
        Decimal("432.54"),
    )
    assert wynik.do_zaplaty == Decimal("2359.30")
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p1") == "1103.27"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p2") == "452.16"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p3") == "1555.43"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p19") == "138.47"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p20") == "94.39"
    # Właściciel finansuje wypadkową sam (art. 16 ust. 4 pkt 1 u.s.u.s.): kolumna ubezpieczonego.
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p23") == "94.39"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p26") == "0.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "1788.29"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "432.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VI/k:p7") == "432.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VII/k:p1") == "138.47"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VII/k:p3") == "138.47"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "2359.30"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p1") == kod_dra
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p2") == "5652.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p3") == "5652.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p4") == "5652.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p5") == "4806.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p6") == "0.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p7") == "4806.00"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:XI/k:p8") == "432.54"


def test_fixture_przechodzi_xsd_i_nie_ma_cudzego_peselu():
    from eliczydlo.core.xsd import WalidatorXSD

    tresc = FIXTURE.read_bytes()
    assert WalidatorXSD(XSD_DIR / kedu.PLIK_XSD).waliduj(tresc).ok
    assert _pole(tresc, "/k:KEDU/k:ZUSDRA/k:II/k:p3") == PESEL_TESTOWY


def test_cli_wypisuje_sciezke_i_sha256(tmp_path: Path, capsys, monkeypatch):
    plik_config, cfg, conn = _baza(tmp_path)
    conn.close()

    kod = main(["--config", str(plik_config), "zus", "dra-kedu", "--okres", "2026-09"])

    assert kod == 0
    wyjscie = capsys.readouterr().out
    plik = _sciezka(cfg, "2026-09")
    assert f"Zapisano: {plik}" in wyjscie
    assert f"SHA-256: {hashlib.sha256(plik.read_bytes()).hexdigest()}" in wyjscie
    assert "432.54" in wyjscie and "import do ePłatnika" in wyjscie


def test_cli_kod_inny_niz_0510_odmowa_zdaniem_o_zakresie(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path, kod_tytulu="05 70 00")
    conn.close()

    kod = main(["--config", str(plik_config), "zus", "dra-kedu", "--okres", "2026-09"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD: Okres ubezpieczenia od 2026-07-14 ma kod tytułu preferencyjnej podstawy (05 70 00)" in wyjscie
    assert "`podatki ulga-skladkowa`" in wyjscie
    assert "Plik DRA NIE powstał." in wyjscie
    assert not _sciezka(cfg, "2026-09").exists()


def _wpis_przeksztalcenia_zus(conn: sqlite3.Connection, wpis: date) -> None:
    """Wpis przekształcenia do KRS w bazie, jak zapisuje go `przeksztalcenie zapisz` (migracja 0199)."""
    conn.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (wpis.isoformat(),))
    conn.commit()


def test_wpis_1_lipca_koniec_30_czerwca_rok_2026_nie_jest_bez_rozliczenia_rocznego(tmp_path: Path):
    """Wpis przekształcenia 1.07.2026, config bez daty końca: ostatni dzień JDG to 30.06.2026. Rok składkowy 2026
    ma działalność od 1.01.2026 do 30.06.2026 (sześć miesięcy podlegania), więc rozliczenie roczne idzie do bloku XII
    DRA za kwiecień 2027 i nie jest brakiem obowiązku. Lipiec–grudzień 2026 do tego rozliczenia nie wchodzą: ich
    liczbę pilnuje `test_podatki_skladka_roczna.py` (wpis 1.07.2026 daje minimum za sześć miesięcy).
    Ręcznie: forma liniowa z profilu od 1.01.2025, nie ryczałt ani karta, więc `_brak_rocznego_rozliczenia` daje False."""
    _plik_config, cfg, conn = _baza(tmp_path, od=date(2026, 1, 1))
    _wpis_przeksztalcenia_zus(conn, date(2026, 7, 1))
    try:
        brak = uslugi_zus._brak_rocznego_rozliczenia(cfg, conn, 2026)
    finally:
        conn.close()
    assert brak is False


def test_rozjazd_daty_konca_w_rocznym_rozliczeniu_odmawia_z_kodem_i_obiema_datami(tmp_path: Path):
    """Config podaje koniec 15.06.2026, wpis przekształcenia 1.07.2026 daje koniec 30.06.2026. Rozliczenie roczne nie
    wybiera jednej z dat: odmowa `zus.dra_rca_roczne_koniec` (pozycja nie powstaje), z obiema datami w komunikacie."""
    _plik_config, cfg, conn = _baza(tmp_path, od=date(2026, 1, 1))
    cfg.dane_surowe["dzialalnosc"]["data_zakonczenia"] = date(2026, 6, 15)
    _wpis_przeksztalcenia_zus(conn, date(2026, 7, 1))
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus._brak_rocznego_rozliczenia(cfg, conn, 2026)
    finally:
        conn.close()
    assert blad.value.kod == "zus.dra_rca_roczne_koniec"
    assert "2026-06-15" in str(blad.value)
    assert "2026-06-30" in str(blad.value)


def test_kwiecien_jdg_bez_pracownikow_zwrot_w_bloku_xii_z_ksiegi_2025(tmp_path: Path):
    # Księga 2025 z `zasiej_ksiege_2025_z_nadplata`: minimum 12 miesięcy podlegania w 2025 (kartoteka od 2020)
    # × 3 499,50 = 41 994,00, większe od 4,9% z 60 000 (2 940,00), więc składka roczna 3 779,46 (9%). Suma
    # miesięcznych 3 779,52, nadpłata 0,06. Poradnik ZUS DRA (przypis 8): nadpłatę ZUS zalicza z urzędu na poczet
    # składek, więc blok XII ją wykazuje (p20, p29), a IX.02 i VI.02 zostają 432,54 (składka za marzec z minimum).
    # Profil liniowy od 1.01.2025 zakłada `zasiej_ksiege_2025_z_nadplata`, drugi profil nałożyłby się na niego.
    _plik_config, cfg, conn = _baza(tmp_path, od=date(2025, 1, 1), forma_profilu=None)
    zasiej_ksiege_2025_z_nadplata(conn)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-04", dzis=DZIS)
    conn.close()

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p1") == "2025"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p14") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p16") == "60000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p17") == "3779.46"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p18") == "3779.52"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p20") == "0.06"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p29") == "0.06"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:XII/k:p19", namespaces=NS) == []
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:XII/k:p28", namespaces=NS) == []
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "432.54"
    assert wynik.do_zaplaty == Decimal("432.54")
    assert wynik.zwrot_roczny == Decimal("0.06")
    assert wynik.doplata_roczna == Decimal("0.00")


def test_xii_doplata_wchodzi_do_vi_i_ix_a_wykazana_jest_w_xii():
    # Dopłata 940,00 (składka roczna 2940,00 − suma miesięcznych 2000,00): VI.02 = 432,54 + 940,00 = 1372,54,
    # IX.02 = VI.07 1372,54 (IV i VII puste). Poradnik ZUS DRA, blok XIII: „Wysokość dopłaty należy również
    # wykazać w blokach VI i IX”. W XII p19 i p28 po 940,00.
    roczna = RocznaSkladkaWlasciciela(
        rok=2025,
        dochod=Decimal("60000.00"),
        podstawa=Decimal("60000.00"),
        skladka_roczna=Decimal("2940.00"),
        suma_miesiecznych=Decimal("2000.00"),
        zbycie_wliczone=False,
        forma="liniowy",
    )
    xml = etree.fromstring(
        kedu.buduj_xml(_dane_dra(okres="2026-04", roczna=roczna), katalog_xsd=XSD_DIR)
    )
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "1372.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "1372.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p19") == "940.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p28") == "940.00"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:XII/k:p20", namespaces=NS) == []


def test_xii_bez_rozliczenia_w_kwietniu_buduje_dra_bez_bloku():
    # Brak rocznego rozliczenia to brak obowiązku (bez działalności w roku składkowym, ryczałt, karta),
    # nie błąd: DRA za kwiecień powstaje bez bloku XII. Wcześniej ta odmowa zabierała całą deklarację.
    xml = kedu.buduj_xml(_dane_dra(okres="2026-04"), katalog_xsd=XSD_DIR)
    assert etree.fromstring(xml).xpath("/k:KEDU/k:ZUSDRA/k:XII", namespaces=NS) == []


def test_dra_wakacje_skladkowe_bez_pracownikow_daje_plik_z_dwoma_rca(tmp_path, monkeypatch):
    """Wakacje składkowe właściciela JDG bez pracowników (grudzień 2026): `dra_kedu` nie odmawia, tylko idzie przez
    `dra_rca_kedu_platnika`, czyli jeden plik KEDU z dwoma raportami RCA (z budżetem i za siebie) i DRA. Ręcznie od
    podstawy 5652,00 zł: E 19,52 % = 1103,27 zł, R 8 % = 452,16 zł, chorobowe 2,45 % = 138,47 zł, wypadkowe 1,67 % = 94,39 zł,
    wszystko z budżetu. IV.10–12 = 1103,27 / 452,16 / 1555,43, IV.28–30 = 138,47 / 94,39 / 232,86, IV.37 = 0,00."""
    _plik_config, cfg, conn = _baza(tmp_path)
    budzet = podatki_skladki_spoleczne.SkladkiSpoleczne(
        kod_tytulu="051000",
        podstawa=Decimal("5652.00"),
        podstawa_chorobowej=Decimal("5652.00"),
        emerytalne=Decimal("1103.27"),
        rentowe=Decimal("452.16"),
        chorobowe=Decimal("138.47"),
        wypadkowe=Decimal("94.39"),
        budzet_emerytalne=Decimal("1103.27"),
        budzet_rentowe=Decimal("452.16"),
        budzet_chorobowe=Decimal("138.47"),
        budzet_wypadkowe=Decimal("94.39"),
    )
    monkeypatch.setattr(podatki_skladki_spoleczne, "tryb_skladek_w_miesiacu", lambda conn_, miesiac, **_: budzet)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=DZIS)
    assert isinstance(wynik, uslugi_zus.PlikDraRcaKedu)
    assert wynik.sciezka.read_bytes() == wynik.xml
    xml = etree.fromstring(wynik.xml)
    rca = xml.xpath("/k:KEDU/k:ZUSRCA", namespaces=NS)
    assert len(rca) == 2
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p1/k:p1") == "0514"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSRCA[1]/k:III/k:B/k:p29") == "1788.29"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSRCA[2]/k:III/k:B/k:p1/k:p1") == "0510"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:III/k:p1") == "1"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p10") == "1103.27"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p11") == "452.16"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p12") == "1555.43"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p28") == "138.47"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p30") == "232.86"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "0.00"
    assert xml.xpath("/k:KEDU/k:ZUSDRA/k:X", namespaces=NS) == []
    # Płatności biorą kwotę z tej samej ścieżki: IX.02 (432,54 zł zdrowotnej) minus zdrowotna właściciela = 0,00 zł.
    assert uslugi_zus.skladki_zus_wlasciciela_do_zaplaty(cfg, conn, "2026-12", DZIS) == Decimal("0.00")
    conn.close()


def test_okres_przed_startem_dzialalnosci_odmowa(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    with pytest.raises(KonfiguracjaError):
        uslugi_zus.dra_kedu(cfg, conn, "2026-06", dzis=DZIS)
    conn.close()
    assert not _sciezka(cfg, "2026-06").exists()


def test_okres_bez_regul_odmowa_z_nazwa_reguly(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    with pytest.raises(PodatkiError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2028-02", dzis=date(2028, 3, 10))
    conn.close()
    assert rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ in str(blad.value)
    assert not _sciezka(cfg, "2028-02").exists()


def test_brak_peselu_odmowa(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path, platnik=False)
    with pytest.raises(NieprawidloweDaneError, match="PESEL"):
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert not _sciezka(cfg, "2026-09").exists()


@pytest.mark.parametrize("pole", ["imie", "nazwisko"])
def test_puste_imie_lub_nazwisko_odmowa(tmp_path: Path, pole: str):
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    stare = 'imie = "Jan"' if pole == "imie" else 'nazwisko = "Testowy"'
    plik_config.write_text(
        plik_config.read_text(encoding="utf-8").replace(stare, f'{pole} = ""'),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    with pytest.raises(KonfiguracjaError, match=pole):
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert not _sciezka(cfg, "2026-09").exists()


def test_kod_tytulu_inny_niz_0510_odmowa(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path, kod_tytulu="05 70 00")
    with pytest.raises(PodatkiError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert "05 70 00" in str(blad.value)
    assert "nie ma zapisanej ulgi" in str(blad.value)
    assert "`podatki ulga-skladkowa`" in str(blad.value)
    assert "Zapisz ulgę" in str(blad.value)
    assert not _sciezka(cfg, "2026-09").exists()


def test_brak_okresu_ubezpieczenia_w_miesiacu_odmowa_z_tym_co_uzupelnic(tmp_path: Path):
    """Okres ubezpieczenia kończy się w środku miesiąca DRA i nie ma
    następnego: od kolejnego dnia zbieg tytułów nie jest potwierdzony, więc
    DRA bez składek społecznych byłaby zgadywaniem."""
    _plik_config, cfg, conn = _baza(tmp_path)
    conn.execute("UPDATE okres_ubezpieczenia SET obowiazuje_do = '2026-09-15'")
    conn.commit()
    with pytest.raises(PodatkiError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert "2026-09" in str(blad.value)
    assert "Uzupełnij profil ubezpieczeniowy" in str(blad.value)
    assert not _sciezka(cfg, "2026-09").exists()


def test_wlasciciel_bez_okresu_w_miesiacu_odmowa_mowi_co_uzupelnic(tmp_path: Path):
    """Właściciel jest w kartotece, ale jego okres ubezpieczenia zaczyna się
    dopiero po miesiącu DRA: odmowa mówi o zakresie programu i o tym, co
    uzupełnić, zanim DRA sięgnie po kod tytułu z pierwszego dnia miesiąca."""
    _plik_config, cfg, conn = _baza(tmp_path)
    conn.execute("UPDATE okres_ubezpieczenia SET obowiazuje_od = '2026-10-01'")
    conn.commit()
    with pytest.raises(PodatkiError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert "nie obejmują całego miesiąca 2026-09" in str(blad.value)
    assert podatki_ubezpieczenie.ZAKRES_SKLADEK in str(blad.value)
    assert "Uzupełnij profil ubezpieczeniowy" in str(blad.value)
    assert not _sciezka(cfg, "2026-09").exists()


def test_odmowa_po_wczesniejszym_pliku_zmienia_mu_nazwe(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.execute("UPDATE ubezpieczony SET aktywny = 0")
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    plik = _sciezka(cfg, "2026-09")
    assert not plik.exists()
    assert plik.with_name(plik.name + ".nieaktualny").exists()
    assert any("nieaktualny" in n for n in blad.value.__notes__)


def _wpis_kpir(
    conn: sqlite3.Connection, miesiac: str, przychod: str, koszt: str, *, lp: int = 1
) -> None:
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ,"
        " kol11_razem_przychod, kol16_razem_wydatki)"
        " VALUES (?, ?, ?, ?, 'Wpis testowy', 'faktura_zakupu', ?, ?)",
        (int(miesiac[:4]), lp, miesiac, f"{miesiac}-10", przychod, koszt),
    )
    conn.commit()


def _profil(conn: sqlite3.Connection, forma: str, od: date = date(2026, 7, 14)) -> None:
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )


@pytest.mark.parametrize(
    ("forma", "dochod", "podstawa", "skladka"),
    [
        # Liniowy 4,9 %: do 8827 zł wychodzi minimum (432,54), niżej też.
        ("liniowy", "3000.00", "4806.00", "432.54"),
        ("liniowy", "8000.00", "8000.00", "432.54"),
        ("liniowy", "8827.00", "8827.00", "432.54"),
        # Powyżej progu 4,9 %, HALF_UP do grosza: 10005,00 * 0,049 = 490,245.
        ("liniowy", "10005.00", "10005.00", "490.25"),
        # Skala 9 %: 10005,00 * 0,09 = 900,45; poniżej minimum podstawa 4806.
        ("skala", "10005.00", "10005.00", "900.45"),
        ("skala", "3000.00", "4806.00", "432.54"),
    ],
)
def test_kwoty_z_kpir_dla_skali_i_liniowego(
    tmp_path: Path, forma: str, dochod: str, podstawa: str, skladka: str
):
    _plik_config, cfg, conn = _baza(tmp_path, forma_profilu=None)
    _profil(conn, forma)
    _wpis_kpir(conn, "2026-08", dochod, "0.00")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert (wynik.forma, wynik.podstawa, wynik.skladka) == (
        forma,
        Decimal(podstawa),
        Decimal(skladka),
    )
    # Sprawdzenie niezależne od `deklaracja`: max(HALF_UP(podstawa * stopa), minimum).
    stopa = Decimal("0.049") if forma == "liniowy" else Decimal("0.09")
    minimum = Decimal("432.54")
    assert wynik.skladka == max(
        (wynik.podstawa * stopa).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), minimum
    )
    pole_skladki = "p4" if forma == "skala" else "p8"
    assert _pole(wynik.xml, f"/k:KEDU/k:ZUSDRA/k:XI/k:{pole_skladki}") == skladka


def test_strata_daje_plik_z_dochodem_zero_i_minimum(tmp_path: Path):
    """Wrzesień ze stratą po zaksięgowaniu kosztów. FAQ ZUS: dochód
    0 zł, podstawa minimalna."""
    _plik_config, cfg, conn = _baza(tmp_path)
    _wpis_kpir(conn, "2026-08", "1000.00", "3000.00")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.dochod_podstawy == Decimal("0")
    assert (wynik.podstawa, wynik.skladka) == (Decimal("4806.00"), Decimal("432.54"))
    xi = "/k:KEDU/k:ZUSDRA/k:XI/k:"
    assert _pole(wynik.xml, xi + "p5") == "true"
    assert _pole(wynik.xml, xi + "p6") == "0.00"
    assert _pole(wynik.xml, xi + "p7") == "4806.00"
    assert _pole(wynik.xml, xi + "p8") == "432.54"
    assert b"-2000" not in wynik.xml
    assert _sciezka(cfg, "2026-09").read_bytes() == wynik.xml
    opis = uslugi_zus.opis_wyniku(wynik)
    assert "Dochód miesiąca poprzedzającego: 0.00 zł (przy stracie" in opis


def test_zysk_mniejszy_od_wczesniejszej_straty_daje_w_dra_dochod_zero(tmp_path: Path):
    """Art. 81 ust. 2c pkt 3 i 4 ustawy o świadczeniach: dochód do składki liczy się narastająco.
    Ręcznie: sierpień 1000 - 3000 = -2000; wrzesień 5000 - 3800 = 1200, narastająco -800, więc DRA za
    październik ma dochód 0,00, a nie 1200,00. Październik 20 000 - 4200 = 15 800, narastająco 15 000,
    więc DRA za listopad ma 15 000,00 i składkę 15 000 * 4,9% = 735,00 (z samego miesiąca byłoby 774,20)."""
    _plik_config, cfg, conn = _baza(tmp_path)
    _wpis_kpir(conn, "2026-08", "1000.00", "3000.00", lp=1)
    _wpis_kpir(conn, "2026-09", "5000.00", "3800.00", lp=2)
    _wpis_kpir(conn, "2026-10", "20000.00", "4200.00", lp=3)

    pazdziernik = uslugi_zus.dra_kedu(cfg, conn, "2026-10", dzis=date(2026, 11, 10))
    listopad = uslugi_zus.dra_kedu(cfg, conn, "2026-11", dzis=date(2026, 12, 10))
    conn.close()

    xi = "/k:KEDU/k:ZUSDRA/k:XI/k:"
    assert _pole(pazdziernik.xml, xi + "p6") == "0.00"
    assert _pole(pazdziernik.xml, xi + "p7") == "4806.00"
    assert _pole(pazdziernik.xml, xi + "p8") == "432.54"
    assert _pole(listopad.xml, xi + "p6") == "15000.00"
    assert _pole(listopad.xml, xi + "p7") == "15000.00"
    assert _pole(listopad.xml, xi + "p8") == "735.00"


def test_strata_w_generatorze_xml_to_zero_w_polu_dochodu():
    dane = _dane_dra(dochod_podstawy=Decimal("-0.01"))
    xml = kedu.buduj_xml(dane, katalog_xsd=XSD_DIR)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p6") == "0.00"


def test_zla_cyfra_kontrolna_peselu_odmowa_bez_wartosci_w_komunikacie():
    with pytest.raises(NieprawidloweDaneError, match="cyfrę kontrolną") as blad:
        kedu.sprawdz_pesel("44051401459", date(1944, 5, 14))
    assert "44051401459" not in str(blad.value)


def test_pesel_niezgodny_z_data_urodzenia_odmowa():
    with pytest.raises(NieprawidloweDaneError, match="nie zgadza się z datą"):
        kedu.sprawdz_pesel(PESEL_TESTOWY, date(1990, 1, 1))


def test_regon_z_liczby_w_toml_i_zla_dlugosc(tmp_path: Path):
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    tresc = plik_config.read_text(encoding="utf-8")

    def cfg_z_regonem(regon_toml: str):
        plik_config.write_text(
            tresc.replace("[firma]\n", f"[firma]\nregon = {regon_toml}\n", 1),
            encoding="utf-8",
        )
        return core_config.wczytaj(sciezka_config=plik_config)

    assert cfg_z_regonem("123456785").firma_regon == "123456785"
    assert cfg_z_regonem('" 12345678512347 "').firma_regon == "12345678512347"
    with pytest.raises(KonfiguracjaError, match="regon"):
        _ = cfg_z_regonem("12345").firma_regon


def test_limit_producenta_jest_z_schemy_kedu():
    """Stała `PRODUCENT_PROGRAMU_LIMIT_ZNAKOW` zgadza się z `maxLength`
    typu `t_program_producent` w schemie KEDU leżącej w repo (postać
    wydana przez organ, nieedytowana) — limit czytany od niezależnej
    strony niż kod produkcyjny."""
    schemat = etree.parse(str(XSD_DIR / kedu.PLIK_XSD))
    maks = schemat.xpath(
        "//xs:simpleType[@name='t_program_producent']"
        "/xs:restriction/xs:maxLength/@value",
        namespaces={"xs": "http://www.w3.org/2001/XMLSchema"},
    )
    assert maks == ["64"]
    assert core_config.PRODUCENT_PROGRAMU_LIMIT_ZNAKOW == int(maks[0])


@pytest.mark.parametrize("wpis", [None, 'producent_programu = ""'])
def test_producent_bez_wpisu_daje_domene_projektu(tmp_path: Path, wpis: str | None):
    """Brak wpisu `[zus]` w configu (i jawnie pusty string) daje wartość
    projektu `eliczydlo.pl` (strona/CNAME), nie placeholder z
    zanonimizowanego kodu."""
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    tresc = plik_config.read_text(encoding="utf-8")
    if wpis is not None:
        plik_config.write_text(tresc.replace("[zus]\n", f"[zus]\n{wpis}\n", 1), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    assert cfg.zus_producent_programu == "eliczydlo.pl"

    conn = db.polacz(cfg.sciezka("baza_danych"))
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert _pole(wynik.xml, "/k:KEDU/k:naglowek.KEDU/k:program/k:producent") == "eliczydlo.pl"


def test_producent_z_configu_trafia_do_naglowka_i_plik_przechodzi_xsd(tmp_path: Path):
    """Wartość z `[zus] producent_programu` (tu: domenowa wartość
    instancji) idzie w całości do `program/producent` nagłówka KEDU,
    a plik DRA jest zgodny z schemą KEDU."""
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    tresc = plik_config.read_text(encoding="utf-8")
    plik_config.write_text(
        tresc.replace('[zus]\n', '[zus]\nproducent_programu = "  firma.example/ksiegowosc  "\n', 1),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    # Białe znaki wokoło wartości to literówka w TOML, nie część nazwy.
    assert cfg.zus_producent_programu == "firma.example/ksiegowosc"

    conn = db.polacz(cfg.sciezka("baza_danych"))
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert _pole(wynik.xml, "/k:KEDU/k:naglowek.KEDU/k:program/k:producent") == (
        "firma.example/ksiegowosc"
    )
    from eliczydlo.core.xsd import WalidatorXSD

    assert WalidatorXSD(XSD_DIR / kedu.PLIK_XSD).waliduj(wynik.xml).ok


def test_producent_za_dlugi_odmowa_przy_odczycie_configu(tmp_path: Path):
    """65 znaków łamie `maxLength` schemy KEDU: odmowa z nazwą pola przy
    odczycie configu, zanim generator zbuduje plik — bez cichego
    obcinania do 64."""
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    tresc = plik_config.read_text(encoding="utf-8")
    za_dlugi = "a" * (core_config.PRODUCENT_PROGRAMU_LIMIT_ZNAKOW + 1)
    plik_config.write_text(
        tresc.replace('[zus]\n', f'[zus]\nproducent_programu = "{za_dlugi}"\n', 1), encoding="utf-8"
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    with pytest.raises(KonfiguracjaError, match="producent_programu"):
        _ = cfg.zus_producent_programu


def test_producent_liczba_w_toml_odmowa(tmp_path: Path):
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    tresc = plik_config.read_text(encoding="utf-8")
    plik_config.write_text(tresc.replace("[zus]\n", "[zus]\nproducent_programu = 123\n", 1), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    with pytest.raises(KonfiguracjaError, match="cudzysłowie"):
        _ = cfg.zus_producent_programu


def test_producent_z_znakiem_poza_xml_odmowa(tmp_path: Path):
    """Znak kontrolny złamałby plik KEDU dopiero w generatorze (treść
    elementu XML 1.0), więc odmowa wychodzi już przy odczycie configu."""
    plik_config, _cfg, conn = _baza(tmp_path)
    conn.close()
    tresc = plik_config.read_text(encoding="utf-8")
    plik_config.write_text(
        tresc.replace('[zus]\n', '[zus]\nproducent_programu = "firma\\u0001x"\n', 1), encoding="utf-8"
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    with pytest.raises(KonfiguracjaError, match="XML"):
        _ = cfg.zus_producent_programu


def test_wynik_niesie_kod_tytulu_i_opis_go_wypisuje(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert wynik.kod_tytulu == "051000"
    assert "kod tytułu 05 10 00" in uslugi_zus.opis_wyniku(wynik)


def test_zlozony_plik_nietykalny_przy_zmienionych_kwotach(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy(),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-09",
        zlozono="2026-10-20 10:00",
        plik_zlozony=wynik.sciezka,
    )
    # Dzień później, te same dane: data wypełnienia (XIII p1) idzie z pliku złożonego, więc bajty są te same.
    assert uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=date(2026, 10, 31)).sha256 == wynik.sha256
    # Zmiana kwot: odmowa, złożony plik zostaje pod swoją nazwą.
    _wpis_kpir(conn, "2026-08", "10005.00", "0.00")
    with pytest.raises(NieprawidloweDaneError, match="już złożona"):
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert wynik.sciezka.read_bytes() == wynik.xml
    assert not wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny").exists()


def test_nie_nadpisuje_wczesniejszego_nieaktualnego(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path)
    plik = _sciezka(cfg, "2026-09")
    uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    stary = plik.with_name(plik.name + ".nieaktualny")
    stary.write_bytes(b"pierwszy")
    conn.execute("UPDATE ubezpieczony SET aktywny = 0")
    conn.commit()
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert stary.read_bytes() == b"pierwszy"
    assert plik.with_name(plik.name + ".nieaktualny.2").exists()


def test_cli_odmowa_kod_1_bez_pliku(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path, platnik=False)
    conn.close()

    kod = main(["--config", str(plik_config), "zus", "dra-kedu", "--okres", "2026-09"])

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "PESEL" in wyjscie and "Plik DRA NIE powstał." in wyjscie
    assert not _sciezka(cfg, "2026-09").exists()


def _dane_dra(**zmiany) -> kedu.DaneDRA:
    pola = dict(
        okres="2026-09",
        nip="1122003017",
        regon=None,
        pesel=PESEL_TESTOWY,
        nazwisko="Testowy",
        imie="Jan",
        data_urodzenia=date(1944, 5, 14),
        kod_tytulu="051000",
        forma="liniowy",
        dochod_podstawy=Decimal("0.00"),
        podstawa=Decimal("4806.00"),
        skladka=Decimal("432.54"),
        data_wypelnienia=DZIS,
        producent="p",
        symbol="s",
        wersja="1",
        termin_przesylania="6",
        nazwa_skrocona="Testowa",
        podstawa_er=Decimal("0.00"),
    )
    pola.update(zmiany)
    return kedu.DaneDRA(**pola)


def test_dra_wlasciciela_niesie_nazwe_skrocona_w_ii_p6():
    """Poradnik ZUS DRA: pole 06 to nazwa skrócona płatnika także dla JDG. Program wpisuje ją z configu, bez zgadywania.
    Przed poprawką II.p6 w DRA właściciela nie było, więc asercja była czerwona."""
    root = etree.fromstring(kedu.buduj_xml(_dane_dra(nazwa_skrocona="Jan Testowy JDG"), katalog_xsd=XSD_DIR))
    assert root.findtext("k:ZUSDRA/k:II/k:p6", namespaces=NS) == "Jan Testowy JDG"
    assert root.findtext("k:ZUSDRA/k:II/k:p3", namespaces=NS) == PESEL_TESTOWY


def test_zgloszenie_zua_bez_skladki_spolecznej_odmawia_wskazaniem_zza():
    """Zbieg z etatem albo ulga na start: zakres ma tylko zdrowotne, więc ZUA to błąd rodzaju. Dobrowolnego
    chorobowego brak, więc generator odmawia przed plikiem."""
    with pytest.raises(NieprawidloweDaneError, match="Złóż ZZA") as blad:
        _zgloszenie("ZUA", podlega=("zdrowotne",))
    assert blad.value.kod == "zus.zgloszenie_dane"


def test_zgloszenie_zza_ze_skladka_spoleczna_odmawia_wskazaniem_zua():
    """ZZA zgłasza tylko do zdrowotnego. Pracownik ze wszystkimi pięcioma składkami to błąd rodzaju."""
    with pytest.raises(NieprawidloweDaneError, match="Złóż ZUA") as blad:
        _zgloszenie("ZZA", podlega=PODLEGA_PRACOWNIKA)
    assert blad.value.kod == "zus.zgloszenie_dane"


def test_zgloszenie_zza_tylko_zdrowotna_przechodzi_xsd():
    """ZZA z samą zdrowotną przechodzi XSD (I p1 zaznaczone)."""
    root = etree.fromstring(_zgloszenie("ZZA", podlega=("zdrowotne",)))
    assert root.findtext("k:ZUSZZA/k:I/k:p1", namespaces=NS) == "true"


def test_skala_kwiecien_xii_z_doplata_skali_w_dra_wlasciciela():
    # Werdykt C086#1: skala, roczna podstawa 120 000,00, składka 9 % = 10 800,00, suma miesięcznych 10 000,00,
    # dopłata 800,00. XII: p4 forma skali, p5 dochód, p8 podstawa, p9 składka, p10 suma, p11 dopłata, p28 łączna
    # dopłata; bez p13 (pole liniowego). VI.02 = 432,54 + 800,00 = 1232,54, a IX.02 równa VI.07.
    roczna = RocznaSkladkaWlasciciela(
        rok=2025,
        dochod=Decimal("120000.00"),
        podstawa=Decimal("120000.00"),
        skladka_roczna=Decimal("10800.00"),
        suma_miesiecznych=Decimal("10000.00"),
        zbycie_wliczone=False,
        forma="skala",
    )
    xml = etree.fromstring(
        kedu.buduj_xml(
            _dane_dra(okres="2026-04", roczna=roczna, forma="skala", dochod_podstawy=Decimal("4806.00")),
            katalog_xsd=XSD_DIR,
        )
    )

    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p4") == "true"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p5") == "120000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p8") == "120000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p9") == "10800.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p10") == "10000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p11") == "800.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:XII/k:p28") == "800.00"
    for pole in ("p13", "p14", "p16", "p17", "p18", "p19", "p20", "p29"):
        assert xml.xpath(f"/k:KEDU/k:ZUSDRA/k:XII/k:{pole}", namespaces=NS) == [], pole
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "1232.54"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "1232.54"


def test_niezgodny_z_xsd_odmowa():
    with pytest.raises(NieprawidloweDaneError):
        kedu.buduj_xml(_dane_dra(nip="123"), katalog_xsd=XSD_DIR)


def test_wakacje_skladki_z_budzetu_w_kolumnie_budzetu():
    """Wakacje 12.2026 przy pełnym ZUS (art. 18d, art. 16 ust. 4a): należne E 1 103,27 zł,
    R 452,16 zł i W 94,39 zł finansuje budżet. Ubezpieczony (p4, p5, p22, p23) ma zero,
    kwoty idą do kolumny budżetu (p10–p12, p28–p30), a IV.37 (p37) nie zawiera
    składek z budżetu, więc IX.02 niesie tylko zdrowotną 432,54 zł."""
    xml = kedu.buduj_xml(
        _dane_dra(
            okres="2026-12",
            podstawa_spol=Decimal("5652.00"),
            podstawa_er=Decimal("5652.00"),
            emerytalne=Decimal("1103.27"),
            rentowe=Decimal("452.16"),
            wypadkowe=Decimal("94.39"),
            budzet_emerytalne=Decimal("1103.27"),
            budzet_rentowe=Decimal("452.16"),
            budzet_wypadkowe=Decimal("94.39"),
        ),
        katalog_xsd=XSD_DIR,
    )
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p1") == "1103.27"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p4") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p5") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p10") == "1103.27"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p12") == "1555.43"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p29") == "94.39"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "432.54"


def test_wyczerpany_limit_zostawia_er_zerowe_bez_odmowy():
    """Roczny limit 30-krotności wyczerpany (art. 19 ust. 3 u.s.u.s.): podstawa emerytalna i rentowa to 0,00,
    więc E i R są zerowe, a X.02 niesie 0,00. Wypadkowa 501,00 zł (30 000,00 zł × 1,67 %) i pełna podstawa
    30 000,00 zł idą do X.04. Odmowa „zerowe składki” nie może tego blokować."""
    xml = kedu.buduj_xml(
        _dane_dra(
            okres="2026-11",
            podstawa_spol=Decimal("30000.00"),
            podstawa_er=Decimal("0.00"),
            podstawa_chorobowej_spol=Decimal("0.00"),
            emerytalne=Decimal("0.00"),
            rentowe=Decimal("0.00"),
            wypadkowe=Decimal("501.00"),
        ),
        katalog_xsd=XSD_DIR,
    )
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:X/k:p2") == "0.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:X/k:p4") == "30000.00"


def test_x02_niesie_przycieta_podstawe_er_a_x04_pelna():
    """Podstawa 5 652,00 zł cięta limitem do 5 000,00 zł: X.02 (E/R) to 5 000,00 zł, X.04 (wypadkowa) to pełna 5 652,00 zł."""
    xml = kedu.buduj_xml(
        _dane_dra(
            okres="2026-11",
            podstawa_spol=Decimal("5652.00"),
            podstawa_er=Decimal("5000.00"),
            podstawa_chorobowej_spol=Decimal("5652.00"),
            emerytalne=Decimal("488.00"),
            rentowe=Decimal("75.00"),
            wypadkowe=Decimal("94.39"),
        ),
        katalog_xsd=XSD_DIR,
    )
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:X/k:p2") == "5000.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:X/k:p4") == "5652.00"


def test_zerowa_skladka_er_przy_dodatniej_podstawie_er_odmawia():
    """Podstawa E/R 5 000,00 zł bez emerytalnej (zero) to niespójny zestaw, a nie wynik limitu: odmowa z nazwą składki."""
    with pytest.raises(NieprawidloweDaneError, match="emerytalne"):
        kedu.buduj_xml(
            _dane_dra(
                podstawa_spol=Decimal("5000.00"),
                podstawa_er=Decimal("5000.00"),
                emerytalne=Decimal("0.00"),
                rentowe=Decimal("75.00"),
                wypadkowe=Decimal("83.50"),
            ),
            katalog_xsd=XSD_DIR,
        )


def test_skladka_er_przy_zerowej_podstawie_er_odmawia():
    """Podstawa E/R zero (limit wyczerpany), a emerytalna 488,00 zł: to sprzeczne, więc odmowa."""
    with pytest.raises(NieprawidloweDaneError, match="podstawa emerytalno-rentowa wynosi zero"):
        kedu.buduj_xml(
            _dane_dra(
                podstawa_spol=Decimal("30000.00"),
                podstawa_er=Decimal("0.00"),
                emerytalne=Decimal("488.00"),
                wypadkowe=Decimal("501.00"),
            ),
            katalog_xsd=XSD_DIR,
        )


# --- SHA-256 pliku złożonego w rejestrze złożeń ---


def test_odnotuj_gotowy_skrot_wyklucza_sie_z_plikiem(tmp_path: Path):
    plik = tmp_path / "z.xml"
    plik.write_bytes(b"abc")
    conn = _conn(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="ALBO"):
        uslugi_zlozenia.odnotuj(
            conn, kontekst=kontekst_testowy(), kanal="zus_dra", rodzaj="ZUS DRA",
            okres="2026-09", zlozono="2026-10-20 10:00",
            plik_zlozony=plik, sha256_pliku=_SHA_ABC,
        )
    id_wpisu = uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst_testowy(), kanal="zus_dra", rodzaj="ZUS DRA",
        okres="2026-09", zlozono="2026-10-20 10:00", sha256_pliku=_SHA_ABC,
    )
    assert [w.sha256_pliku for w in uslugi_zlozenia.lista(conn) if w.id == id_wpisu] == [_SHA_ABC]
    conn.close()


def _conn(tmp_path: Path) -> sqlite3.Connection:
    conn = db.polacz(tmp_path / "z.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    return conn


def test_odnotuj_liczy_sha256_pliku_o_znanym_skrocie(tmp_path: Path):
    plik = tmp_path / "zlozony.xml"
    plik.write_bytes(b"abc")
    conn = _conn(tmp_path)

    id_wpisu = uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy(),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-09",
        zlozono="2026-10-20 10:00",
        plik_zlozony=plik,
    )

    wpis = next(w for w in uslugi_zlozenia.lista(conn) if w.id == id_wpisu)
    assert wpis.sha256_pliku == _SHA_ABC
    assert [p.sha256_pliku for p in uslugi_zlozenia.zestawienie(conn)] == [_SHA_ABC]
    conn.close()


def test_odnotuj_bez_pliku_zostawia_null(tmp_path: Path):
    conn = _conn(tmp_path)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy(),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-09",
        zlozono="2026-10-20 10:00",
    )
    assert [w.sha256_pliku for w in uslugi_zlozenia.lista(conn)] == [None]
    conn.close()


def test_odnotuj_nieistniejacy_plik_odmowa_bez_wpisu(tmp_path: Path):
    conn = _conn(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="nie-ma.xml"):
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy(),
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres="2026-09",
            zlozono="2026-10-20 10:00",
            plik_zlozony=tmp_path / "nie-ma.xml",
        )
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    conn.close()


def test_odnotuj_z_oczekiwanym_skrotem_innym_niz_plik_odmowa_bez_wpisu(tmp_path: Path):
    """Okno i strona (F-D) podają skrót z wydruku; inny plik na dysku to odmowa."""
    plik = tmp_path / "zlozony.xml"
    plik.write_bytes(b"abc")
    conn = _conn(tmp_path)
    wspolne = dict(
        kontekst=kontekst_testowy(), kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-09", zlozono="2026-10-20"
    )
    with pytest.raises(NieprawidloweDaneError, match="inny SHA-256"):
        uslugi_zlozenia.odnotuj(conn, plik_zlozony=plik, oczekiwany_sha256="0" * 64, **wspolne)
    with pytest.raises(ValueError, match="bez plik_zlozony"):
        uslugi_zlozenia.odnotuj(conn, oczekiwany_sha256=_SHA_ABC, **wspolne)
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0

    uslugi_zlozenia.odnotuj(conn, plik_zlozony=plik, oczekiwany_sha256=_SHA_ABC.upper(), **wspolne)
    assert [w.sha256_pliku for w in uslugi_zlozenia.lista(conn)] == [_SHA_ABC]
    conn.close()


def test_okres_spoza_wzorca_odmowa_przed_sciezka(tmp_path: Path):
    _plik_config, cfg, conn = _baza(tmp_path, platnik=False)
    conn.close()
    with pytest.raises(ValueError):
        uslugi_zus.sciezka_pliku(cfg, "../../x")


def test_cli_zlozenia_dodaj_z_plikiem_zlozonym(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza(tmp_path)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    kod = main(
        [
            "--config", str(plik_config), "zlozenia", "dodaj",
            "--kanal", "zus_dra", "--rodzaj", "ZUS DRA", "--okres", "2026-09",
            "--zlozono", "2026-10-20 10:00", "--plik-zlozony", str(wynik.sciezka),
        ]
    )
    assert kod == 0
    capsys.readouterr()

    assert main(["--config", str(plik_config), "zlozenia", "lista"]) == 0
    assert f"SHA-256 pliku: {wynik.sha256}" in capsys.readouterr().out


def test_dra_liczy_pierwszy_miesiac_z_proporcji_bez_recznej_sumy(tmp_path: Path):
    """Pełny ZUS od 14. lipca 2026 z najniższą podstawą 5 652,00 zł: DRA za lipiec liczy składki
    z podstawy proporcjonalnej do dni (art. 18 ust. 9 u.s.u.s.), 5 652,00 × 18 / 31 = 3 281,81 zł.
    Ręczna suma za ten miesiąc nie jest potrzebna, więc program jej nie przyjmuje.
    Ręcznie: emerytalna 3 281,81 × 19,52 % = 640,61 zł, rentowa × 8 % = 262,54 zł, wypadkowa
    × 1,67 % = 54,81 zł; zdrowotna to minimum 9 % z 4 806,00 zł = 432,54 zł. IX.02 = 957,96 + 432,54."""
    _plik, cfg, conn = _baza(
        tmp_path,
        zakres=("emerytalne", "rentowe", "wypadkowe", "zdrowotne"),
        podstawa_deklarowana="5652.00",
        podstawa_er_z_etatu=None,
    )
    with pytest.raises(NieprawidloweDaneError, match="program liczy sam"):
        podatki_skladki_spoleczne.zapisz_skladke_reczna(
            conn, miesiac="2026-07", kwota=Decimal("1234.56")
        )

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-07", dzis=DZIS)
    conn.close()
    assert wynik.sciezka.is_file()
    x = wynik.xml
    assert wynik.do_zaplaty == Decimal("1390.50")
    # Podstawa proporcjonalna idzie do X.02 i X.04, składki liczone od niej do bloku IV.
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:X/k:p2") == "3281.81"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p1") == "640.61"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p2") == "262.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p20") == "54.81"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p23") == "54.81"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IV/k:p37") == "957.96"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:VI/k:p7") == "432.54"
    assert _pole(x, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "1390.50"


OSOBA_ZGLOSZENIA = kedu.OsobaZgloszenia(
    pesel=PESEL_TESTOWY, nazwisko="Testowy", imie="Jan", data_urodzenia=date(1944, 5, 14)
)
#: Dane z karty osoby (blok IV): fikcyjne, bez dobrowolnego chorobowego.
DANE_OSOBOWE = kedu.DaneZgloszenia(
    nazwisko_rodowe="Nowak",
    obywatelstwo="polskie",
    plec="M",
    kod_zawodu="214301",
    kod_oddzialu_nfz="07R",
    adres_zameldowania=kedu.Adres(
        kod_pocztowy="00001", miejscowosc="Testowo", gmina=None, ulica="Testowa", numer_domu="1",
        numer_lokalu=None, telefon=None,
    ),
    adres_zamieszkania=None,
    adres_korespondencyjny=None,
)


#: Pracownik ma wszystkie pięć składek obowiązkowo, chorobowe też (art. 6 ust. 1 pkt 1 u.s.u.s.).
PODLEGA_PRACOWNIKA = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
#: ZZA zgłasza tylko do ubezpieczenia zdrowotnego, więc zakres osoby ma samą zdrowotną.
PODLEGA_ZZA = ("zdrowotne",)


def _zgloszenie(rodzaj: str = "ZUA", **zmiany) -> bytes:
    pola = dict(
        kod_tytulu="011000",
        data_powstania=date(2027, 1, 4),
        dane_osobowe=DANE_OSOBOWE,
        podlega=PODLEGA_ZZA if rodzaj == "ZZA" else PODLEGA_PRACOWNIKA,
        dobrowolne_chorobowe_od=None,
        nip_platnika="1122003017",
        producent="p",
        symbol="s",
        wersja="1",
        katalog_xsd=XSD_DIR,
    )
    pola.update(zmiany)
    return kedu.buduj_zgloszenie_xml(rodzaj, OSOBA_ZGLOSZENIA, **pola)


def test_dra_korekta_numer_02_przechodzi_kedu_i_numer_sie_odczytuje(tmp_path):
    """Korekta DRA: I.p2.p1 = 02 przechodzi XSD (generator waliduje przed zwrotem), a numer wraca z pliku."""
    xml = kedu.buduj_xml(_dane_dra(numer=2), katalog_xsd=XSD_DIR)
    assert kedu.numer_deklaracji_z_xml(xml) == 2
    assert kedu.numer_deklaracji_z_xml(kedu.buduj_xml(_dane_dra(), katalog_xsd=XSD_DIR)) == 1


def test_numer_deklaracji_z_pliku_bez_numeru_to_none():
    """Plik spoza KEDU z DRA nie ma numeru: rejestr zapisuje wpis bez numeru, a nie odmawia."""
    assert kedu.numer_deklaracji_z_xml(b"<nie-kedu/>") is None
    assert kedu.numer_deklaracji_z_xml(b"%PDF-1.4") is None


def test_numer_dra_poza_dwoma_cyframi_odmowa_bez_pliku():
    with pytest.raises(NieprawidloweDaneError, match="1-99"):
        kedu.buduj_xml(_dane_dra(numer=100), katalog_xsd=XSD_DIR)


def test_data_urodzenia_z_peselu_testowego():
    assert kedu.data_urodzenia_z_pesel(PESEL_TESTOWY) == date(1944, 5, 14)


def test_termin_zgloszenia_ustawowy_w_sobote_przesuwa_terminarz_na_poniedzialek():
    """2.01.2027 + 7 dni = 9.01.2027, sobota. `kedu` zwraca datę ustawową; przesunięcie na poniedziałek 11.01
    (art. 57 § 4 KPA przez art. 123 u.s.u.s.) robi `najblizsze`, a `data_ustawowa` zostaje 9.01."""
    assert date(2027, 1, 9).weekday() == 5
    termin = kedu.termin_zgloszenia(date(2027, 1, 2), "ZUA")
    assert termin == (date(2027, 1, 9), "ZUA")
    wynik = najblizsze(
        date(2027, 1, 1),
        reguly_cykliczne=(),
        terminy_jednorazowe=[termin],
    )
    assert [(t.data, t.data_ustawowa, t.opis) for t in wynik] == [(date(2027, 1, 11), date(2027, 1, 9), "ZUA")]


def test_termin_zgloszenia_z_dnia_wolnego_przesuwa_sie_za_swieta_i_weekend():
    # 17.12.2026 + 7 dni = 24.12.2026 (czwartek, Wigilia wolna od 2025 r.). 25.12 piątek (święto), 26.12 sobota i
    # święto, 27.12 niedziela: pierwszy dzień roboczy to poniedziałek 28.12.2026.
    assert date(2026, 12, 24).weekday() == 3 and date(2026, 12, 28).weekday() == 0
    wynik = najblizsze(
        date(2026, 12, 17),
        reguly_cykliczne=(),
        terminy_jednorazowe=[kedu.termin_zgloszenia(date(2026, 12, 17), "ZUA")],
    )
    assert [(t.data, t.data_ustawowa) for t in wynik] == [(date(2026, 12, 28), date(2026, 12, 24))]


def test_termin_wyrejestrowania_z_soboty_przesuwa_sie_na_poniedzialek():
    # Ostatni dzień tytułu 2.01.2027 (sobota) + 7 dni = 9.01.2027, sobota: termin przechodzi na 11.01.2027.
    wynik = najblizsze(
        date(2027, 1, 3),
        reguly_cykliczne=(),
        terminy_jednorazowe=[kedu.termin_wyrejestrowania(date(2027, 1, 2), "ZWUA")],
    )
    assert [(t.data, t.data_ustawowa) for t in wynik] == [(date(2027, 1, 11), date(2027, 1, 9))]


def test_termin_zgloszenia_7_dni_od_umowy_od_4_stycznia():
    # 4.01.2027 (poniedziałek) + 7 dni = 11.01.2027.
    termin = kedu.termin_zgloszenia(date(2027, 1, 4), "ZUA")
    assert termin == (date(2027, 1, 11), "ZUA")


def test_zua_niesie_date_powstania_platnika_osobe_i_tytul():
    xml = _zgloszenie()
    root = etree.fromstring(xml)
    # Data powstania obowiązku idzie do VI p1 i VII p1; I p3 (data nadania) wypełnia ZUS, więc jej nie ma.
    assert root.findtext("k:ZUSZUA/k:I/k:p1", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:I/k:p3", NS) is None
    assert root.findtext("k:ZUSZUA/k:VI/k:p1", namespaces=NS) == "2027-01-04"
    assert root.findtext("k:ZUSZUA/k:VII/k:p1", namespaces=NS) == "2027-01-04"
    assert root.findtext("k:ZUSZUA/k:II/k:p1", namespaces=NS) == "1122003017"
    assert root.findtext("k:ZUSZUA/k:III/k:p1", namespaces=NS) == PESEL_TESTOWY
    assert root.findtext("k:ZUSZUA/k:III/k:p5", namespaces=NS) == "TESTOWY"
    assert root.findtext("k:ZUSZUA/k:III/k:p6", namespaces=NS) == "JAN"
    assert root.findtext("k:ZUSZUA/k:III/k:p7", namespaces=NS) == "1944-05-14"
    # Kod 01 10 00 (011000) rozpada się na 4 znaki podmiotu, prawo do emerytury i niepełnosprawność.
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p1", namespaces=NS) == "0110"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p2", namespaces=NS) == "0"
    assert root.findtext("k:ZUSZUA/k:V/k:p1/k:p3", namespaces=NS) == "0"


def test_zza_przechodzi_xsd_z_ta_sama_osoba():
    root = etree.fromstring(_zgloszenie("ZZA"))
    assert root.find("k:ZUSZZA", NS) is not None
    # ZZA to zgłoszenie do ubezpieczenia zdrowotnego: I p1 zaznaczone, data powstania w VI p1.
    assert root.findtext("k:ZUSZZA/k:I/k:p1", namespaces=NS) == "true"
    assert root.find("k:ZUSZZA/k:I/k:p3", NS) is None
    assert root.findtext("k:ZUSZZA/k:VI/k:p1", namespaces=NS) == "2027-01-04"


def test_zua_blok_iv_niesie_nazwisko_rodowe_obywatelstwo_i_plec():
    """Blok IV (`t_DEOZ`): p2 nazwisko rodowe, p3 obywatelstwo, p4 płeć. Imienia p1 program nie wpisuje."""
    root = etree.fromstring(_zgloszenie("ZUA"))
    assert root.findtext("k:ZUSZUA/k:IV/k:p2", namespaces=NS) == "NOWAK"
    assert root.findtext("k:ZUSZUA/k:IV/k:p3", namespaces=NS) == "POLSKIE"
    assert root.findtext("k:ZUSZUA/k:IV/k:p4", namespaces=NS) == "M"
    assert root.find("k:ZUSZUA/k:IV/k:p1", NS) is None


def test_zza_blok_iv_tak_samo_jak_zua():
    root = etree.fromstring(_zgloszenie("ZZA"))
    assert root.findtext("k:ZUSZZA/k:IV/k:p2", namespaces=NS) == "NOWAK"
    assert root.findtext("k:ZUSZZA/k:IV/k:p4", namespaces=NS) == "M"


@pytest.mark.parametrize(
    ("dane", "nazwa_pola"),
    [
        (replace(DANE_OSOBOWE, nazwisko_rodowe=None), "nazwisko rodowe (blok IV p2)"),
        (replace(DANE_OSOBOWE, obywatelstwo="  "), "obywatelstwo (blok IV p3)"),
        (replace(DANE_OSOBOWE, plec=None), "płeć (blok IV p4)"),
        (replace(DANE_OSOBOWE, kod_zawodu=""), "kod wykonywanego zawodu"),
        (replace(DANE_OSOBOWE, kod_oddzialu_nfz=None), "kod oddziału NFZ"),
        (
            replace(DANE_OSOBOWE, adres_zameldowania=replace(DANE_OSOBOWE.adres_zameldowania, kod_pocztowy=None)),
            "adres zameldowania: kod pocztowy",
        ),
        (
            replace(DANE_OSOBOWE, adres_zameldowania=replace(DANE_OSOBOWE.adres_zameldowania, numer_domu=" ")),
            "adres zameldowania: numer domu",
        ),
        (
            replace(
                DANE_OSOBOWE,
                adres_zamieszkania=kedu.Adres(
                    kod_pocztowy="00002", miejscowosc=None, gmina=None, ulica="Druga", numer_domu="2",
                    numer_lokalu=None, telefon=None,
                ),
            ),
            "adres zamieszkania: miejscowość",
        ),
        (
            replace(
                DANE_OSOBOWE,
                adres_korespondencyjny=kedu.AdresKorespondencyjny(
                    kod_pocztowy="00003", miejscowosc="Poczta", ulica="Trzecia", numer_domu=None,
                    numer_lokalu=None, telefon=None,
                ),
            ),
            "adres do korespondencji: numer domu",
        ),
    ],
)
def test_zua_bez_danych_osobowych_odmawia_z_nazwa_pola(dane, nazwa_pola):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zgloszenie("ZUA", dane_osobowe=dane)
    assert blad.value.kod == "zus.zgloszenie_brak_danych"
    assert nazwa_pola in str(blad.value)


def test_zua_z_adresem_w_miejscowosci_bez_ulic_powstaje_bez_pola_ulicy():
    adres = replace(DANE_OSOBOWE.adres_zameldowania, ulica=None)
    root = etree.fromstring(_zgloszenie("ZUA", dane_osobowe=replace(DANE_OSOBOWE, adres_zameldowania=adres)))
    assert root.find("k:ZUSZUA/k:XI/k:p4", NS) is None
    assert root.findtext("k:ZUSZUA/k:XI/k:p5", namespaces=NS) == "1"


#: Adresy zamieszkania i do korespondencji, różne od zameldowania, do testów bloków XII, XIII, IX i X.
ADRESY_INNE = dict(
    adres_zamieszkania=kedu.Adres(
        kod_pocztowy="00002", miejscowosc="Inne", gmina=None, ulica="Druga", numer_domu="2",
        numer_lokalu="3", telefon="123456789",
    ),
    adres_korespondencyjny=kedu.AdresKorespondencyjny(
        kod_pocztowy="00003", miejscowosc="Poczta", ulica="Trzecia", numer_domu="4", numer_lokalu=None,
        telefon=None,
    ),
)


def test_zua_niesie_kod_zawodu_nfz_i_adresy_w_blokach_x_vii_xi_xii_xiii():
    """Kod zawodu w X p1, kod NFZ w VII p2, adresy w XI, XII i XIII. Brak gminy zamieszkania to pominięty element,
    a skrytka pocztowa (p6 w XIII) nie jest wpisywana. ZUA V niesie tylko kod tytułu."""
    dane = replace(DANE_OSOBOWE, **ADRESY_INNE)
    root = etree.fromstring(_zgloszenie("ZUA", dane_osobowe=dane))
    assert root.findtext("k:ZUSZUA/k:X/k:p1", namespaces=NS) == "214301"
    assert root.findtext("k:ZUSZUA/k:VII/k:p2", namespaces=NS) == "07R"
    assert root.find("k:ZUSZUA/k:V/k:p2", namespaces=NS) is None
    assert root.findtext("k:ZUSZUA/k:XI/k:p2", namespaces=NS) == "Testowo"
    assert root.find("k:ZUSZUA/k:XII/k:p3", namespaces=NS) is None
    assert root.findtext("k:ZUSZUA/k:XII/k:p6", namespaces=NS) == "3"
    assert root.findtext("k:ZUSZUA/k:XII/k:p7", namespaces=NS) == "123456789"
    assert root.findtext("k:ZUSZUA/k:XIII/k:p3", namespaces=NS) == "Trzecia"
    assert root.findtext("k:ZUSZUA/k:XIII/k:p4", namespaces=NS) == "4"
    assert root.find("k:ZUSZUA/k:XIII/k:p6", namespaces=NS) is None


def test_zza_niesie_kod_zawodu_nfz_i_adresy_w_blokach_v_vi_viii_ix_x():
    """ZZA: kod zawodu w V p2, kod NFZ w VI p2, adresy w VIII, IX i X."""
    dane = replace(DANE_OSOBOWE, **ADRESY_INNE)
    root = etree.fromstring(_zgloszenie("ZZA", dane_osobowe=dane))
    assert root.findtext("k:ZUSZZA/k:V/k:p2", namespaces=NS) == "214301"
    assert root.findtext("k:ZUSZZA/k:VI/k:p2", namespaces=NS) == "07R"
    assert root.findtext("k:ZUSZZA/k:VIII/k:p1", namespaces=NS) == "00001"
    assert root.findtext("k:ZUSZZA/k:IX/k:p1", namespaces=NS) == "00002"
    assert root.findtext("k:ZUSZZA/k:X/k:p1", namespaces=NS) == "00003"


def test_zua_bez_ubezpieczenia_zdrowotnego_nie_wymaga_kodu_nfz():
    """Kod NFZ idzie do VII tylko przy ubezpieczeniu zdrowotnym. Bez niego w karcie plik powstaje bez bloku VII."""
    dane = replace(DANE_OSOBOWE, kod_oddzialu_nfz=None)
    root = etree.fromstring(_zgloszenie("ZUA", dane_osobowe=dane, podlega=("emerytalne", "rentowe", "wypadkowe")))
    assert root.find("k:ZUSZUA/k:VII", namespaces=NS) is None


def test_zua_zlecenia_z_dobrowolnym_chorobowym_niesie_wniosek_w_bloku_viii():
    """Zleceniobiorca bez obowiązkowego chorobowego: VI p4 pusta, VIII p5 zaznaczone i od dnia w p6 (art. 14 ust. 1
    i 1a u.s.u.s.). Plik przechodzi XSD, czyli `buduj_zgloszenie_xml` nie odmawia."""
    podlega = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
    root = etree.fromstring(
        _zgloszenie("ZUA", podlega=podlega, dobrowolne_chorobowe_od=date(2027, 1, 4))
    )
    assert root.findtext("k:ZUSZUA/k:VI/k:p2", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VI/k:p3", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:VI/k:p4", NS) is None
    assert root.findtext("k:ZUSZUA/k:VI/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces=NS) == "2027-01-04"


def test_zua_pracownika_ma_chorobowe_obowiazkowe_i_bez_bloku_viii():
    """Pracownik: chorobowe to obowiązkowe ubezpieczenie, więc VI p4 zaznaczone, a VIII nie ma wniosku."""
    root = etree.fromstring(_zgloszenie("ZUA"))
    assert root.findtext("k:ZUSZUA/k:VI/k:p4", namespaces=NS) == "true"
    assert root.find("k:ZUSZUA/k:VIII", NS) is None


def test_zza_nie_niesie_wniosku_o_dobrowolne_chorobowe():
    """ZZA nie ma wniosku o chorobowe: podanie daty w ZZA to odmowa, a nie cicha zmiana pliku. Wniosek to składka
    społeczna, więc odmawia reguła rodzaju i komunikat mówi „Złóż ZUA”."""
    with pytest.raises(NieprawidloweDaneError, match="Złóż ZUA") as blad:
        _zgloszenie("ZZA", dobrowolne_chorobowe_od=date(2027, 1, 4))
    assert blad.value.kod == "zus.zgloszenie_dane"


def test_rud_odmawia_z_kodem_i_kanalem_wedlug_zus_pl():
    # RUD nie ma typu w kedu_5_7.xsd, więc odmowa niesie kanał z zus.pl (formularz na eZUS).
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zgloszenie("RUD")
    assert blad.value.kod == "zus.zgloszenie_brak_wzoru"
    assert "kedu_5_7.xsd" in str(blad.value)
    assert "eZUS" in str(blad.value)


def _wyrejestrowanie(kod_tytulu: str = "051000", kod_przyczyny: str = "100") -> bytes:
    return kedu.buduj_wyrejestrowanie_xml(
        OSOBA_ZGLOSZENIA,
        kod_tytulu,
        date(2027, 9, 30),
        kod_przyczyny,
        nip_platnika="1122003017",
        producent="p",
        symbol="s",
        wersja="1",
        katalog_xsd=XSD_DIR,
    )


def test_zwua_niesie_przyczyne_z_wykazu_i_dzien_po_ostatnim_dniu_tytulu():
    # Ostatni dzień tytułu 30.09.2027: wyrejestrowanie z dniem następnym, czyli 1.10.2027 (IV p2).
    root = etree.fromstring(_wyrejestrowanie())
    assert root.findtext("k:ZUSZWUA/k:I/k:p1", namespaces=NS) == "true"
    assert root.findtext("k:ZUSZWUA/k:II/k:p1", namespaces=NS) == "1122003017"
    assert root.findtext("k:ZUSZWUA/k:III/k:p1", namespaces=NS) == PESEL_TESTOWY
    # Kod 05 10 00 (051000): podmiot 0510, prawo do emerytury 0, stopień niepełnosprawności 0.
    assert root.findtext("k:ZUSZWUA/k:IV/k:p1/k:p1", namespaces=NS) == "0510"
    assert root.findtext("k:ZUSZWUA/k:IV/k:p1/k:p2", namespaces=NS) == "0"
    assert root.findtext("k:ZUSZWUA/k:IV/k:p1/k:p3", namespaces=NS) == "0"
    assert root.findtext("k:ZUSZWUA/k:IV/k:p2", namespaces=NS) == "2027-10-01"
    assert root.findtext("k:ZUSZWUA/k:IV/k:p3", namespaces=NS) == "100"
    assert root.find("k:ZUSZWUA/k:V", NS) is None


@pytest.mark.parametrize("kod_przyczyny", ["100", "500", "600", "700", "750", "800"])
def test_zwua_kazdy_kod_z_wykazu_przechodzi_xsd(kod_przyczyny):
    root = etree.fromstring(_wyrejestrowanie(kod_przyczyny=kod_przyczyny))
    assert root.findtext("k:ZUSZWUA/k:IV/k:p3", namespaces=NS) == kod_przyczyny


def test_zwua_kod_przyczyny_spoza_wykazu_odmawia():
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wyrejestrowanie(kod_przyczyny="200")
    assert blad.value.kod == "zus.zgloszenie_dane"


def test_zwua_pracownika_odmawia_bo_blok_v_nie_jest_wypelniany():
    # Kod 01 10 00 to pracownik: jego wyrejestrowanie niesie blok V, którego program nie wypełnia.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wyrejestrowanie(kod_tytulu="011000")
    assert blad.value.kod == "zus.zgloszenie_brak_bloku_v"


@pytest.mark.parametrize(
    ("powstanie", "kod", "oczekiwany"),
    [
        # Mały ZUS Plus od 3.01.2028 (poniedziałek): 3.01 + 7 dni = 10.01 jest wcześniej niż koniec stycznia, więc 31.01.2028.
        (date(2028, 1, 3), "059000", date(2028, 1, 31)),
        # Od 26.01.2028 (środa): 26.01 + 7 dni = 2.02 jest później niż koniec stycznia, więc 2.02.2028.
        (date(2028, 1, 26), "059200", date(2028, 2, 2)),
        # Zwykły tytuł z tego samego startu: bez reguły stycznia, 3.01 + 7 dni = 10.01.2028.
        (date(2028, 1, 3), "051000", date(2028, 1, 10)),
        # Mały ZUS Plus od marca: 6.03 + 7 dni = 13.03.2028.
        (date(2028, 3, 6), "059000", date(2028, 3, 13)),
    ],
)
def test_termin_zua_maly_zus_plus_startujacego_w_styczniu(powstanie, kod, oczekiwany):
    # Art. 36 ust. 4b u.s.u.s.: termin to późniejszy z dwóch: koniec stycznia albo 7 dni od powstania obowiązku.
    # Dni tygodnia liczone ręcznie (1.01.2028 to sobota), bez świąt w tych datach.
    assert kedu.termin_zgloszenia(powstanie, "ZUA", kod_tytulu=kod) == (oczekiwany, "ZUA")


def test_termin_wyrejestrowania_7_dni_od_ostatniego_dnia_tytulu():
    # 30.09.2027 + 7 dni = 7.10.2027, czwartek: termin liczy się od dnia ustania tytułu.
    assert date(2027, 10, 7).weekday() == 3
    assert kedu.termin_wyrejestrowania(date(2027, 9, 30), "ZWUA") == (date(2027, 10, 7), "ZWUA")


def test_pesel_z_bledna_cyfra_kontrolna_odmawia():
    osoba = kedu.OsobaZgloszenia(
        pesel="44051401459", nazwisko="Testowy", imie="Jan", data_urodzenia=date(1944, 5, 14)
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        kedu.buduj_zgloszenie_xml(
            "ZUA", osoba, "011000", date(2027, 1, 4),
            dane_osobowe=DANE_OSOBOWE, podlega=PODLEGA_PRACOWNIKA, dobrowolne_chorobowe_od=None,
            nip_platnika="1122003017", producent="p", symbol="s", wersja="1", katalog_xsd=XSD_DIR,
        )
    assert blad.value.kod == "zus.zgloszenie_dane"


def test_data_urodzenia_rozna_od_pesel_odmawia():
    osoba = kedu.OsobaZgloszenia(
        pesel=PESEL_TESTOWY, nazwisko="Testowy", imie="Jan", data_urodzenia=date(1944, 5, 15)
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        kedu.buduj_zgloszenie_xml(
            "ZUA", osoba, "011000", date(2027, 1, 4),
            dane_osobowe=DANE_OSOBOWE, podlega=PODLEGA_PRACOWNIKA, dobrowolne_chorobowe_od=None,
            nip_platnika="1122003017", producent="p", symbol="s", wersja="1", katalog_xsd=XSD_DIR,
        )
    assert blad.value.kod == "zus.zgloszenie_dane"


def test_zua_tylko_ze_zdrowotna_odmawia_bo_to_zza():
    # Sama zdrowotna nie ma składki społecznej ani wniosku o chorobowe: ZUA z pustym blokiem VI byłoby złym formularzem.
    # Bez poprawki plik powstawał, a ZZA buduje się osobno.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zgloszenie(podlega=("zdrowotne",))
    assert blad.value.kod == "zus.zgloszenie_dane"
    assert "ZZA" in str(blad.value)
    assert _zgloszenie("ZZA", podlega=("zdrowotne",))


def test_kod_tytulu_bez_sześciu_cyfr_odmawia():
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zgloszenie(kod_tytulu="0110")
    assert blad.value.kod == "zus.zgloszenie_dane"


# --- DRA cz. II (ZUSDRA2) przy Małym ZUS Plus: art. 18c ust. 9 pkt 2 u.s.u.s. ---
#
# Dane programu za 2026: przychód 100 000,00 zł i dochód 60 000,00 zł z zamkniętego roku KPiR,
# forma liniowa. Podstawa na 2027: 60 000 × 30 / 365 = 4 931,5068… → 4 931,51 zł przeciętnego
# miesięcznego dochodu (ust. 4), × 0,5 = 2 465,755 → 2 465,76 zł (ust. 3). Mieści się w widełkach
# 2027-01 (30 % minimum 4 806 zł = 1 441,80 zł; 60 % prognozy 9 420 zł = 5 652,00 zł).

ROK_DRA_CZ2 = "2027-01"
ZUSDRA2_DZIS = date(2027, 2, 10)
PODSTAWA_MZP = "2465.76"
ZAKRES_MZP = ("emerytalne", "rentowe", "chorobowe", "wypadkowe")


def _baza_mzp(tmp_path: Path, *, forma: str = "liniowy"):
    """Właściciel na Małym ZUS Plus od 1.01.2025: okres 05 90 00 z pełnym zakresem i podstawą
    2 465,76 zł, ulga maly_zus_plus, profil `forma` od 1.01.2025."""
    plik_config, cfg, conn = _baza(
        tmp_path,
        kod_tytulu="05 90 00",
        zakres=ZAKRES_MZP,
        podstawa_deklarowana=PODSTAWA_MZP,
        podstawa_er_z_etatu=None,
        od=date(2025, 1, 1),
        forma_profilu=forma,
    )
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
    )
    return plik_config, cfg, conn


def _zamkniety_rok_2026(conn: sqlite3.Connection) -> None:
    """Rok 2026 w KPiR: przychód 100 000,00 zł, koszty 40 000,00 zł, zapieczętowany dochód 60 000,00 zł."""
    _wpis_kpir(conn, "2026-06", "100000.00", "40000.00")
    conn.execute(
        "INSERT INTO zamkniecie_roku (rok, suma_kontrolna, dochod_roczny, "
        "remanent_poczatkowy, remanent_koncowy) VALUES (2026, 'test', '60000.00', '0.00', '0.00')"
    )
    conn.commit()


def test_dra_za_styczen_mzp_niesie_zusdra2_z_danych_programu(tmp_path: Path):
    _plik_config, cfg, conn = _baza_mzp(tmp_path)
    _zamkniety_rok_2026(conn)
    wynik = uslugi_zus.dra_kedu(cfg, conn, ROK_DRA_CZ2, dzis=ZUSDRA2_DZIS)
    conn.close()

    assert wynik.dra_cz2 == kedu.DaneDraCz2(
        przychod=Decimal("100000.00"),
        dochod=Decimal("60000.00"),
        podstawa=Decimal(PODSTAWA_MZP),
        forma="liniowy",
    )
    cz2 = "/k:KEDU/k:ZUSDRA2"
    assert wynik.xml.count(b"<ZUSDRA2") == 1 and b'id_dokumentu="2"' in wynik.xml
    assert _pole(wynik.xml, cz2 + "/k:I/k:p1") == "01"
    assert _pole(wynik.xml, cz2 + "/k:I/k:p2") == "2027"
    assert _pole(wynik.xml, cz2 + "/k:III/k:p1") == "100000.00"
    assert _pole(wynik.xml, cz2 + "/k:III/k:p2") == PODSTAWA_MZP
    assert _pole(wynik.xml, cz2 + "/k:III/k:p3") == "60000.00"
    assert _pole(wynik.xml, cz2 + "/k:IV/k:p5") == "100000.00"
    assert _pole(wynik.xml, cz2 + "/k:IV/k:p6") == "60000.00"
    assert _pole(wynik.xml, cz2 + "/k:V/k:p1") == ZUSDRA2_DZIS.isoformat()
    # Blok ZUSDRA (deklaracja za styczeń) zostaje jak był: ten sam okres i ta sama podstawa składek.
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:I/k:p2/k:p2") == ROK_DRA_CZ2
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p2") == PODSTAWA_MZP
    from eliczydlo.core.xsd import WalidatorXSD

    assert WalidatorXSD(XSD_DIR / kedu.PLIK_XSD).waliduj(wynik.xml).ok
    assert "DRA cz. II (ZUSDRA2" in uslugi_zus.opis_wyniku(wynik)


def test_dra_cz2_nie_ma_w_lutym_gdy_mzp_trwa_od_stycznia(tmp_path: Path):
    _plik_config, cfg, conn = _baza_mzp(tmp_path)
    _zamkniety_rok_2026(conn)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2027-02", dzis=date(2027, 3, 10))
    conn.close()

    assert wynik.dra_cz2 is None
    assert b"ZUSDRA2" not in wynik.xml


def test_pierwszy_miesiac_mzp_po_przerwie_w_kartotece(tmp_path: Path):
    """Okres Małego ZUS Plus zaczyna się 1 marca 2027: marzec to pierwszy miesiąc MZP, kwiecień
    już nie (dzień przed nim jest w okresie MZP)."""
    _plik_config, cfg, conn = _baza(
        tmp_path, kod_tytulu="05 90 00", podstawa_deklarowana=PODSTAWA_MZP, od=date(2027, 3, 1)
    )
    uid = conn.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    conn.close()
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert uslugi_zus._pierwszy_miesiac_mzp(conn, uid, "2027-01") is True
        assert uslugi_zus._pierwszy_miesiac_mzp(conn, uid, "2027-03") is True
        assert uslugi_zus._pierwszy_miesiac_mzp(conn, uid, "2027-04") is False
    finally:
        conn.close()


def test_dra_cz2_rok_niezamkniety_odmawia_bez_pliku(tmp_path: Path):
    _plik_config, cfg, conn = _baza_mzp(tmp_path)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, ROK_DRA_CZ2, dzis=ZUSDRA2_DZIS)
    conn.close()

    assert blad.value.kod == "zus.dra_cz2_rok_niezamkniety"
    assert "kpir zamknij-rok" in str(blad.value)
    assert not _sciezka(cfg, ROK_DRA_CZ2).exists()


def test_ryczałt_nie_ma_dra_wiec_zusdra2_nie_powstaje(tmp_path: Path):
    """Silnik składki zdrowotnej nie liczy ryczałtu, więc odmowa wychodzi przed blokiem ZUSDRA2
    i bez pliku. Dopóki silnik nie obsługuje tej formy, program nie wpisuje jej kwot z domysłu."""
    _plik_config, cfg, conn = _baza_mzp(tmp_path, forma="ryczalt")
    _zamkniety_rok_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, ROK_DRA_CZ2, dzis=ZUSDRA2_DZIS)
    conn.close()

    assert blad.value.kod == "podatki.forma_opodatkowania_nieobslugiwana"
    assert not _sciezka(cfg, ROK_DRA_CZ2).exists()


def test_dra_cz2_zmiana_formy_w_roku_odmawia(tmp_path: Path):
    """Forma zmieniona 1 lipca 2026: przychód i dochód z roku są jedną sumą, bez podziału na formy."""
    _plik_config, cfg, conn = _baza_mzp(tmp_path)
    conn.execute("UPDATE profil_podatkowy SET obowiazuje_do = '2026-06-30'")
    conn.commit()
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    _zamkniety_rok_2026(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, ROK_DRA_CZ2, dzis=ZUSDRA2_DZIS)
    conn.close()

    assert blad.value.kod == "zus.dra_cz2_zmiana_formy"
    assert not _sciezka(cfg, ROK_DRA_CZ2).exists()


def test_ryczalt_w_mzp_mowi_ze_dra_za_miesiac_nie_powstaje(tmp_path: Path):
    """Odmowa dla ryczałtu w DRA cz. II wychodzi przed plikiem, więc komunikat musi mówić, że DRA za ten miesiąc
    nie powstaje. Stary tekst zapewniał, że składka ryczałtu w bloku XI powstaje normalnie, a plik i tak nie powstawał."""
    _plik_config, cfg, conn = _baza_mzp(tmp_path, forma="ryczalt")
    _zamkniety_rok_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, ROK_DRA_CZ2, dzis=ZUSDRA2_DZIS)
    conn.close()

    assert blad.value.kod == "podatki.forma_opodatkowania_nieobslugiwana"
    assert "DRA za 2027-01 nie powstaje" in str(blad.value)
    assert "powstaje normalnie" not in str(blad.value)
    assert "w ePłatniku" in str(blad.value)
    assert not _sciezka(cfg, ROK_DRA_CZ2).exists()


def test_wznowienie_po_zawieszeniu_w_mzp_niesie_zusdra2_w_pierwszej_dra_roku(tmp_path: Path):
    """MZP w kartotece trwa od 1.01.2025 i nie zostal zamkniety na czas zawieszenia (1.01 do 28.02.2027).
    Wznowienie 1 marca: DRA za marzec to pierwsza DRA w roku, wiec niesie ZUSDRA2 (art. 18c ust. 9 pkt 2).
    Przed poprawka dzien przed marcem nalezal do okresu MZP i blok nie powstawal.
    Kwoty z danych programu: przychod 100 000,00 i dochod 60 000,00 z zamknietego 2026 (`_zamkniety_rok_2026`),
    podstawa 2 465,76 (PODSTAWA_MZP)."""
    _plik_config, cfg, conn = _baza_mzp(tmp_path)
    _zamkniety_rok_2026(conn)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-01-01', '2027-02-28', 'wniosek testowy')"
    )
    conn.commit()
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2027-03", dzis=date(2027, 4, 10))
    conn.close()

    assert wynik.dra_cz2 == kedu.DaneDraCz2(
        przychod=Decimal("100000.00"),
        dochod=Decimal("60000.00"),
        podstawa=Decimal(PODSTAWA_MZP),
        forma="liniowy",
    )
    assert wynik.xml.count(b"<ZUSDRA2") == 1
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA2/k:I/k:p2") == "2027"


def test_cli_styczen_mzp_wypisuje_zusdra2(tmp_path: Path, capsys):
    plik_config, cfg, conn = _baza_mzp(tmp_path)
    _zamkniety_rok_2026(conn)
    conn.close()

    kod = main(["--config", str(plik_config), "zus", "dra-kedu", "--okres", ROK_DRA_CZ2])

    wyjscie = capsys.readouterr().out
    plik = _sciezka(cfg, ROK_DRA_CZ2)
    assert kod == 0, wyjscie
    assert f"SHA-256: {hashlib.sha256(plik.read_bytes()).hexdigest()}" in wyjscie
    assert "DRA cz. II (ZUSDRA2, art. 18c ust. 9 pkt 2): przychód za 2026 100000.00 zł" in wyjscie
    assert b"<ZUSDRA2" in plik.read_bytes()


def test_dra_cz2_w_generatorze_odmawia_formy_spoza_zasad_ogolnych():
    dane = _dane_dra(
        okres=ROK_DRA_CZ2,
        dra_cz2=kedu.DaneDraCz2(
            przychod=Decimal("100000.00"),
            dochod=Decimal("60000.00"),
            podstawa=Decimal(PODSTAWA_MZP),
            forma="karta",
        ),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        kedu.buduj_xml(dane, katalog_xsd=XSD_DIR)
    assert blad.value.kod == "zus.dra_cz2_forma"


def test_dra_cz2_strata_za_rok_idzie_jako_zero_w_iii_3_i_iv_6():
    """Strata za rok poprzedni: przychód 20 000,00 zł, dochód -12 000,00 zł. Ręcznie: III.3 i IV.6 to 0,00
    (jak blok XI, ZUS FAQ „Zmiany od 2022 r.”), III.1 i IV.5 to 20 000,00. Przed poprawką generator odmawiał
    kodem zus.dra_kedu („kwota ujemna”) i DRA za styczeń nie powstawała."""
    dane = _dane_dra(
        okres=ROK_DRA_CZ2,
        dra_cz2=kedu.DaneDraCz2(
            przychod=Decimal("20000.00"),
            dochod=Decimal("-12000.00"),
            podstawa=Decimal(PODSTAWA_MZP),
            forma="liniowy",
        ),
    )
    xml = kedu.buduj_xml(dane, katalog_xsd=XSD_DIR)
    cz2 = "/k:KEDU/k:ZUSDRA2"
    assert _pole(xml, cz2 + "/k:III/k:p1") == "20000.00"
    assert _pole(xml, cz2 + "/k:III/k:p3") == "0.00"
    assert _pole(xml, cz2 + "/k:IV/k:p5") == "20000.00"
    assert _pole(xml, cz2 + "/k:IV/k:p6") == "0.00"


def test_zlozona_dra_nie_zmienia_sie_dzien_po_zlozeniu(tmp_path: Path):
    # Data wypełnienia (XIII p1) to dzień generowania. Dane te same, dzień później: bez poprawki skrót
    # innego dnia różni się od złożonego, więc zwykłe generowanie odmawia `zus.dra_zlozona_inna`, a korekta
    # tworzy pustą DRA 02. Kwota 2026-09 z danych wzorca: zdrowotna 4806,00 × 9 % = 432,54 (VI p2, IX p2).
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy(),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-09",
        zlozono="2026-10-30 10:00",
        plik_zlozony=wynik.sciezka,
    )
    dzien_pozniej = date(2026, 10, 31)
    ponowny = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=dzien_pozniej)
    assert ponowny.sha256 == wynik.sha256
    assert ponowny.do_zaplaty == Decimal("432.54")
    with pytest.raises(NieprawidloweDaneError, match="nie zmieniły się"):
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=dzien_pozniej, korekta=True)
    conn.close()
    assert wynik.sciezka.read_bytes() == wynik.xml
    assert not wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny").exists()


def test_korekta_dra_odnotowanej_bez_pliku_idzie_z_ostrzezeniem(tmp_path: Path):
    # DRA wysłana z ePłatnika jest odnotowana bez pliku (wpis bez SHA-256). Korekta nie ma z czym porównać danych,
    # ale nie może być zablokowana: numer 2 (ostatnia odnotowana + 1), XIII p1 to dzień generowania, a wydruk niesie
    # ostrzeżenie. Bez poprawki odmowa `zus.dra_zlozona_brak_pliku`, a korekty nie ma.
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy(),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-09",
        zlozono="2026-10-20 10:00",
    )
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS, korekta=True)
    conn.close()

    assert wynik.numer == 2
    assert wynik.sciezka == uslugi_zus.sciezka_pliku(cfg, "2026-09", 2)
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XIII/k:p1") == DZIS.isoformat()
    assert wynik.ostrzezenie is not None and "nie została porównana" in wynik.ostrzezenie
    assert wynik.ostrzezenie in uslugi_zus.opis_wyniku(wynik)


def test_podglad_dra_nie_rusza_plikow(tmp_path: Path):
    # Podgląd po zapisie, a potem zmiana dochodu miesiąca poprzedniego (przychód 20 000 zł za sierpień): plik zostaje
    # taki sam bajt w bajt, nie powstaje `.nieaktualny`, a skrót podglądu jest inny niż skrót pliku.
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    zapisany = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    katalog = _sciezka(cfg, "2026-09").parent
    pliki_przed = sorted(p.name for p in katalog.iterdir())
    bajty_przed = zapisany.sciezka.read_bytes()
    _wpis_kpir(conn, "2026-08", "20000.00", "0")
    podglad = uslugi_zus.podglad_dra(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert sorted(p.name for p in katalog.iterdir()) == pliki_przed
    assert zapisany.sciezka.read_bytes() == bajty_przed
    assert not zapisany.sciezka.with_name(zapisany.sciezka.name + ".nieaktualny").exists()
    assert podglad.sha256 != zapisany.sha256


def test_zapis_dra_ze_starym_skrotem_odmawia(tmp_path: Path):
    # Zapis z oczekiwanym skrótem, którego dane na dziś nie dają: odmowa przed zapisem. Wcześniejszy plik ma tę samą
    # nazwę i bajty, a nie zostaje oznaczony jako nieaktualny.
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    wczesniejszy = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    bajty = wczesniejszy.sciezka.read_bytes()
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS, oczekiwany_sha256="0" * 64)
    conn.close()
    assert blad.value.kod == "zus.dra_podglad_nieaktualny"
    assert wczesniejszy.sciezka.read_bytes() == bajty
    assert not wczesniejszy.sciezka.with_name(wczesniejszy.sciezka.name + ".nieaktualny").exists()


def test_zapis_dra_z_skrotem_podgladu_zapisuje_ten_plik(tmp_path: Path):
    # Podgląd i zapis z tymi samymi danymi i tym samym dniem: zapis z skrótem podglądu idzie i daje te same bajty.
    _plik_config, cfg, conn = _baza(tmp_path)
    oznacz_podmiot(conn)
    podglad = uslugi_zus.podglad_dra(cfg, conn, "2026-09", dzis=DZIS)
    zapisany = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS, oczekiwany_sha256=podglad.sha256)
    conn.close()
    assert zapisany.sha256 == podglad.sha256
    assert zapisany.sciezka.read_bytes() == zapisany.xml


def test_kwiecien_bez_dzialalnosci_w_roku_skladkowym_bez_bloku_xii(tmp_path: Path):
    # Start 1.03.2026: rok składkowy 2025 (luty 2025 – styczeń 2026) nie ma żadnego miesiąca działalności,
    # więc nie ma czego rozliczać. DRA za kwiecień powstaje z samą składką miesięczną: podstawa minimalna
    # 4806,00 × 9 % = 432,54 (zdrowotna właściciela, dochód 0). Bez poprawki odmowa `podatki.rozliczenie_niemozliwe`.
    _plik_config, cfg, conn = _baza(tmp_path, od=date(2026, 3, 1))
    oznacz_podmiot(conn)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-04", dzis=date(2026, 5, 10))
    conn.close()
    assert wynik.skladka == Decimal("432.54")
    assert etree.fromstring(wynik.xml).xpath("/k:KEDU/k:ZUSDRA/k:XII", namespaces=NS) == []


def test_cli_zlozenia_dodaj_nie_przyjmuje_zrodla_program(tmp_path: Path, capsys):
    """Człowiek nie odnotowuje wysyłki programu: `--zrodlo program` odrzuca argparse, a rejestr zostaje pusty.
    Pozostaje zwykły wpis, który zapisuje `recznie`. Skutek liczony ręcznie: jedna DRA, zero wpisów po odmowie."""
    plik_config, cfg, conn = _baza(tmp_path)
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    with pytest.raises(SystemExit) as odmowa:
        main(
            [
                "--config", str(plik_config), "zlozenia", "dodaj",
                "--kanal", "zus_dra", "--rodzaj", "ZUS DRA", "--okres", "2026-09",
                "--zlozono", "2026-10-20 10:00", "--plik-zlozony", str(wynik.sciezka),
                "--zrodlo", "program",
            ]
        )
    assert odmowa.value.code == 2
    assert "--zrodlo" in capsys.readouterr().err

    conn = db.polacz(cfg.sciezka("baza_danych"))
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    conn.close()

    assert main(
        [
            "--config", str(plik_config), "zlozenia", "dodaj",
            "--kanal", "zus_dra", "--rodzaj", "ZUS DRA", "--okres", "2026-09",
            "--zlozono", "2026-10-20 10:00", "--plik-zlozony", str(wynik.sciezka),
        ]
    ) == 0
    conn = db.polacz(cfg.sciezka("baza_danych"))
    assert conn.execute("SELECT zrodlo FROM zlozenie").fetchall() == [("recznie",)]
    conn.close()


def test_chorobowa_z_dzialalnosci_przy_etacie_od_minimum_odmawia(tmp_path: Path):
    """Etat 4 806,00 zł równy minimum wynagrodzenia z 2026 r. wyłącza z działalności obowiązkowe
    emerytalne i rentowe (art. 9 ust. 1 i 1a u.s.u.s.), więc dobrowolne chorobowe z działalności
    (art. 11 ust. 2) nie ma podstawy: DRA za wrzesień 2026 nie powstaje."""
    _plik_config, cfg, conn = _baza(
        tmp_path,
        pesel="75031500005",
        data_urodzenia="1975-03-15",
        zakres=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
        podstawa_er_z_etatu="4806.00",
    )
    with pytest.raises(PodatkiError, match="nie są obowiązkowe") as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"
    assert not _sciezka(cfg, "2026-09").exists()


def test_chorobowa_z_dzialalnosci_przy_etacie_ponizej_minimum_zostaje(tmp_path: Path):
    """Etat o grosz niższy od minimum (4 805,99 zł) nie wyłącza emerytalnej i rentowej z działalności
    (art. 9 ust. 1a u.s.u.s.), więc dobrowolne chorobowe zostaje. Składka 5 652,00 zł × 2,45 % = 138,47 zł,
    jak w teście bez etatu."""
    _plik_config, cfg, conn = _baza(
        tmp_path,
        pesel="75031500005",
        data_urodzenia="1975-03-15",
        zakres=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
        podstawa_er_z_etatu="4805.99",
    )
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p19") == "138.47"


def test_preferencyjne_chorobowa_przy_etacie_od_minimum_odmawia(tmp_path: Path):
    """Kod 05 70 00 z podstawą preferencyjną 1 441,80 zł (30 % minimalnego wynagrodzenia) i chorobowym, przy etacie
    4 806,00 zł w 2026 r. Etat równy minimum wyłącza emerytalną i rentową z działalności (art. 9 ust. 1 i 1a),
    a dobrowolne chorobowe z działalności tego wymaga (art. 11 ust. 2). Ulga nie znosi tej odmowy, więc DRA za
    wrzesień 2026 nie powstaje."""
    _plik_config, cfg, conn = _baza(
        tmp_path,
        pesel="75031500005",
        data_urodzenia="1975-03-15",
        kod_tytulu="05 70 00",
        zakres=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="1441.80",
        podstawa_er_z_etatu="4806.00",
    )
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="preferencyjne_skladki",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_prawna="art. 18a ustawy o systemie ubezpieczeń społecznych",
        byly_pracodawca=False,
    )
    with pytest.raises(PodatkiError, match="nie są obowiązkowe") as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"
    assert not _sciezka(cfg, "2026-09").exists()


def test_mzp_chorobowa_przy_etacie_od_minimum_odmawia(tmp_path: Path):
    """Kod 05 90 00 (Mały ZUS Plus) z podstawą MZP na 2026 r., chorobowym i etatem 4 806,00 zł (minimum 2026).
    Tak jak przy 05 70: etat od minimum wyłącza E i R z działalności (art. 9 ust. 1 i 1a), a dobrowolne chorobowe
    tego wymaga (art. 11 ust. 2). Ulga `maly_zus_plus` jest zapisana, więc odmowa idzie z kontroli chorobowej, a nie z
    brakującej ulgi. DRA za wrzesień 2026 nie powstaje. Ulga MZP nie przyjmuje odpowiedzi o byłego pracodawcę."""
    _plik_config, cfg, conn = _baza(
        tmp_path,
        pesel="75031500005",
        data_urodzenia="1975-03-15",
        kod_tytulu="05 90 00",
        zakres=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="3000.00",
        podstawa_er_z_etatu="4806.00",
    )
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
    )
    with pytest.raises(PodatkiError, match="nie są obowiązkowe") as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"
    assert not _sciezka(cfg, "2026-09").exists()


def test_kwiecien_jdg_niezaplacona_skladka_jest_w_wydruku_dra(tmp_path, monkeypatch):
    """Ręcznie: roczne rozliczenie z testu wyżej (składka roczna 3779,46 zł, nadpłata 0,06 zł) z jednym dopiskiem:
    składka za 2025-12 nie jest zapłacona w całości. Sprawdzam, że zdanie wchodzi do `uwaga_roczna` i do wydruku
    `opis_wyniku`. Przed poprawką wydruk nie zawierał tego pola, więc asercja na „UWAGA: Składka…” padała."""
    import dataclasses

    _plik_config, cfg, conn = _baza(tmp_path, od=date(2025, 1, 1), forma_profilu=None)
    zasiej_ksiege_2025_z_nadplata(conn)
    prawdziwe = uslugi_zus._roczne_rozliczenie_wlasciciela
    monkeypatch.setattr(
        uslugi_zus,
        "_roczne_rozliczenie_wlasciciela",
        lambda *args, **kwargs: dataclasses.replace(prawdziwe(*args, **kwargs), skladki_niezaplacone=("2025-12",)),
    )
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-04", dzis=DZIS)
    conn.close()

    assert wynik.uwaga_roczna.startswith("Składka społeczna właściciela nie jest zapłacona w całości za: 2025-12.")
    assert "UWAGA: Składka społeczna właściciela nie jest zapłacona w całości za: 2025-12." in uslugi_zus.opis_wyniku(
        wynik
    )


def test_uwaga_o_niezaplaconej_skladce_mowi_o_roku_zaplaty_wplaty(tmp_path, monkeypatch):
    """Zdanie przy niezapłaconej składce mówi, że wpłata wchodzi w odliczenie roku, w którym została zapłacona.
    Ręcznie: grudzień 2025 zapłacony w 2027 nie zmienia DRA za kwiecień 2027, bo odliczenie jest kasowe.
    Przed poprawką zdanie kazało tylko „przelicz DRA za kwiecień”, co sugerowało, że kwota się zmieni."""
    from eliczydlo.uslugi import zus as uslugi_zus_mod

    zdanie = uslugi_zus_mod._uwaga_niezaplaconych(("2025-12",))

    assert "dopisz brakującą wpłatę" in zdanie
    assert "wpłata z dniem w roku dochodu" in zdanie
    assert "wpłata późniejsza wejdzie do odliczenia w roku zapłaty" in zdanie
