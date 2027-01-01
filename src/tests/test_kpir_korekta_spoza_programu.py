"""Korekta zakupu, której oryginał jest spoza programu (NrKSeFN albo ujęty przed programem), albo
oryginał nie był kosztem w KPiR (pominięty, reprezentacja). Program nie sprawdzi sam kosztu, którego
nie ma w bazie, więc zmniejszenie idzie tylko z jawnym potwierdzeniem użytkownika. Korekta zwiększająca
nie wymaga oryginału. Oryginał niebędący kosztem daje korektę samego VAT.

Kwoty liczone ręcznie: koszt 1000,00 zł netto w 12.2026, korekta -300,00 zł netto otrzymana 10.03.2027
(dzień w Polsce 10.03.2027), więc marzec 2027 nie ma kosztów: 300,00 zł zmniejszenia to przychód
(art. 22 ust. 7d ustawy o PIT). Zwiększenie +200,00 zł netto w marcu 2027 to koszt 200,00 zł.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

ZERO = Decimal("0")
_NAMESPACE = "http://crd.gov.pl/wzor/2025/06/25/13775/"


@pytest.fixture
def conn_uslugi(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _wstaw_fakture(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    netto: str,
    vat: str = "0.00",
    data_wystawienia: str,
    data_przyjecia_ksef: str,
    rodzaj_faktury: str | None = None,
    data_nadania: str | None = None,
    sciezka_xml: str = "x.xml",
    reprezentacja: int = 0,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd,
            reprezentacja
        ) VALUES (?, ?, '1112223344', 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, ?, 'ok', ?)
        """,
        (
            nr_ksef,
            f"FV/{nr_ksef}",
            data_wystawienia,
            data_przyjecia_ksef,
            data_nadania or data_wystawienia,
            data_wystawienia,
            netto,
            vat,
            str(Decimal(netto) + Decimal(vat)),
            sciezka_xml,
            rodzaj_faktury,
            reprezentacja,
        ),
    )
    conn.commit()
    return cur.lastrowid


def _remanenty(conn: sqlite3.Connection) -> None:
    for rok in (2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=ZERO)


def _zaksieguj_zakup_12_2026(conn: sqlite3.Connection, *, nr_ksef: str, netto: str = "1000.00") -> int:
    zakup = _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto,
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    kpir_model.zaksieguj_fakture_zakupu(conn, zakup, miesiac="2026-12", kolumna_kosztu="15")
    return zakup


def _xml_korekty(tmp_path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """Korekta wskazuje oryginał numerem KSeF (`NrKSeFFaKorygowanej`)."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NAMESPACE}"><Fa>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _xml_korekty_spoza_ksef(tmp_path, nazwa: str) -> str:
    """Korekta wskazuje oryginał wystawiony poza KSeF (`NrKSeFN`, bez numeru KSeF)."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NAMESPACE}"><Fa>'
        "<DaneFaKorygowanej><NrFaKorygowanej>FV/ZAK-PRZED</NrFaKorygowanej><NrKSeFN>1</NrKSeFN>"
        "</DaneFaKorygowanej></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _wpis_korekty(conn: sqlite3.Connection, faktura_id: int) -> tuple | None:
    return conn.execute(
        "SELECT miesiac, kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()


def _korekta_spoza_ksef(conn, tmp_path, *, netto: str, nr_ksef: str = "KOR-PRZED") -> int:
    return _wstaw_fakture(
        conn, nr_ksef=nr_ksef, netto=netto, rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty_spoza_ksef(tmp_path, f"{nr_ksef}.xml"),
    )


def test_zmniejszajaca_spoza_programu_bez_potwierdzenia_odmawia_z_droga(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał spoza KSeF i bez potwierdzenia: program nie zmniejszy kosztu, którego nie zna. Odmowa
    mówi, jakie potwierdzenie podać, i nie zapisuje ani wpisu KPiR, ani VAT."""
    _remanenty(conn_uslugi)
    korekta = _korekta_spoza_ksef(conn_uslugi, tmp_path, netto="-300.00")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_oryginal_spoza_programu"
    assert "oryginał spoza programu, koszt był ujęty" in str(blad.value)
    assert _wpis_korekty(conn_uslugi, korekta) is None
    assert conn_uslugi.execute("SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)).fetchone()[0] == 0


def test_zmniejszajaca_spoza_programu_z_potwierdzeniem_idzie_w_miesiacu_otrzymania(conn_uslugi, cfg, kontekst, tmp_path):
    """Z potwierdzeniem zmniejszenie wchodzi w miesiącu otrzymania (marzec 2027, art. 22 ust. 7c). Marzec nie ma
    kosztów, więc 300,00 zł zmniejszenia to przychód: kol. 10 = 300,00, kol. 15 = 0. VAT idzie do rejestru."""
    _remanenty(conn_uslugi)
    korekta = _korekta_spoza_ksef(conn_uslugi, tmp_path, netto="-300.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
        oryginal_spoza_programu=True, przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    miesiac, przychod, koszt = _wpis_korekty(conn_uslugi, korekta)
    assert wynik.wpis_id is not None and miesiac == "2027-03"
    assert Decimal(przychod) == Decimal("300") and Decimal(koszt) == ZERO
    assert wynik.rejestr_vat_id is not None


def test_bledu_spoza_programu_z_miesiacem_pierwotnego_kosztu(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta poprawia błąd, oryginał spoza programu: z potwierdzeniem i miesiącem pierwotnego kosztu (grudzień
    2026) zmniejszenie idzie do grudnia. Grudzień ma własny koszt 1000,00 zł z innej faktury, więc -300,00 zł
    zmniejsza go: kol. 15 = -300,00, kol. 10 = 0."""
    _remanenty(conn_uslugi)
    _zaksieguj_zakup_12_2026(conn_uslugi, nr_ksef="ZAK-INNY", netto="1000.00")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BLAD-PRZED", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty_spoza_ksef(tmp_path, "kor-blad-przed.xml"),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="blad_rachunkowy",
        oryginal_spoza_programu=True, kontekst=kontekst,
    )

    miesiac, przychod, koszt = _wpis_korekty(conn_uslugi, korekta)
    assert wynik.wpis_id is not None and miesiac == "2026-12"
    assert Decimal(koszt) == Decimal("-300") and Decimal(przychod) == ZERO


def test_bledu_spoza_programu_bez_potwierdzenia_mowi_jak_podac_miesiac(conn_uslugi, cfg, kontekst, tmp_path):
    """Bez potwierdzenia korekta poprawiająca błąd dostaje odmowę, która mówi, że trzeba podać oryginał spoza
    programu i miesiąc pierwotnego kosztu. Nic nie jest zapisane."""
    _remanenty(conn_uslugi)
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BLAD-BEZ", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty_spoza_ksef(tmp_path, "kor-blad-bez.xml"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2026-12", kolumna_kosztu="15", przyczyna_korekty="blad_rachunkowy", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_oryginal_spoza_programu"
    assert "miesiąc pierwotnego kosztu" in str(blad.value)
    assert _wpis_korekty(conn_uslugi, korekta) is None


def test_zwiekszajaca_nie_wymaga_oryginalu(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta zwiększająca koszt (+200,00 zł) z oryginałem spoza KSeF i bez żadnego potwierdzenia idzie
    w miesiącu otrzymania: koszt 200,00 zł, bez przychodu."""
    _remanenty(conn_uslugi)
    korekta = _korekta_spoza_ksef(conn_uslugi, tmp_path, netto="200.00", nr_ksef="KOR-PLUS")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    miesiac, przychod, koszt = _wpis_korekty(conn_uslugi, korekta)
    assert wynik.wpis_id is not None and miesiac == "2027-03"
    assert Decimal(koszt) == Decimal("200") and Decimal(przychod) == ZERO


def test_zwiekszajaca_z_potwierdzeniem_odmawia(conn_uslugi, cfg, kontekst, tmp_path):
    """Potwierdzenie oryginału nie ma sensu przy korekcie zwiększającej: odmowa, nic nie zapisane."""
    _remanenty(conn_uslugi)
    korekta = _korekta_spoza_ksef(conn_uslugi, tmp_path, netto="200.00", nr_ksef="KOR-PLUS-2")

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
            oryginal_spoza_programu=True, przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_zwiekszajaca_z_potwierdzeniem"
    assert _wpis_korekty(conn_uslugi, korekta) is None


def test_oryginal_nie_byl_kosztem_daje_sam_vat(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał z reprezentacji nie jest kosztem (art. 23 ust. 1 pkt 23 PIT): korekta -300,00 zł zmienia tylko VAT.
    Wpisu KPiR nie ma, rejestr VAT dostaje zapis, faktura jest zaksięgowana, a wynik mówi, że to sam VAT."""
    _remanenty(conn_uslugi)
    zakup_repr = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-REPR", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00", reprezentacja=1,
    )
    # Oryginał reprezentacji zaksięgowany z prawem `brak` ma wiersz rejestru, więc korekta bierze `brak` z niego.
    rv_model.zasilanie_zakup(conn_uslugi, zakup_repr, prawo_do_odliczenia="brak")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-REPR", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-repr.xml", "ZAK-REPR"),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15", przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert wynik.wpis_id is None and wynik.rejestr_vat_id is not None
    assert _wpis_korekty(conn_uslugi, korekta) is None
    assert conn_uslugi.execute("SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)).fetchone()[0] == 1
    # Rejestr VAT się zmienił, więc jego plik eksportu za rok otrzymania niesie wiersz korekty.
    (plik,) = [p for p in wynik.eksport if p.name == "rejestr-vat-zakup-2027.csv"]
    assert "FV/KOR-REPR" in plik.read_text(encoding="utf-8-sig")
    assert conn_uslugi.execute("SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (korekta,)).fetchone()[0] == "zaksiegowana"
    # Bez wpisu KPiR dziennik jest jedynym śladem zmiany VAT naliczonego w okresie.
    operacje = [w["operacja"] for w in dziennik.wpisy_encji(conn_uslugi, encja="faktura_zakupu", encja_id=korekta)]
    assert "ksiegowanie_faktury_zakupu_tylko_vat" in operacje


def test_korekta_tylko_vat_oryginal_pominiety_bez_wiersza_odmawia(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał pominięty (`ksef pomin`) nie ma wiersza w rejestrze VAT, więc jego VAT 230,00 zł nie był odliczony.
    Korekta -1000,00 zł netto i -230,00 zł VAT nie wpisuje K_43 = -230,00 zł z domyślnym prawem: odmowa z drogą.
    Kwoty ręcznie: 1000,00 zł netto + 230,00 zł VAT = 1230,00 zł brutto; korekta -1230,00 zł brutto."""
    _remanenty(conn_uslugi)
    oryginal = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-POM", netto="1000.00", vat="230.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
    )
    conn_uslugi.execute("INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'test')", (oryginal,))
    conn_uslugi.commit()
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-POM", netto="-1000.00", vat="-230.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-pom.xml", "ZAK-POM"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
            przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_vat_bez_odliczenia_oryginalu"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0
    assert conn_uslugi.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (korekta,)
    ).fetchone()[0] != "zaksiegowana"


@pytest.mark.parametrize("odliczenie", [None, "pelne"])
def test_korekta_tylko_vat_bierze_prawo_z_oryginalu(conn_uslugi, cfg, kontekst, tmp_path, odliczenie):
    """Oryginał reprezentacji z wierszem `pelne` (VAT 230,00 zł). Korekta -230,00 zł VAT dostaje `pelne` z oryginału,
    także gdy użytkownik podaje `pelne` jawnie, bo to jest zgodne z oryginałem: K_43 = -230,00 zł."""
    _remanenty(conn_uslugi)
    oryginal = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-REP-V", netto="1000.00", vat="230.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00", reprezentacja=1,
        sciezka_xml=plik_xml_zakupu(conn_uslugi, "zakup-zak-rep-v"),
    )
    rv_model.zasilanie_zakup(conn_uslugi, oryginal, prawo_do_odliczenia="pelne")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-REP-V", netto="-1000.00", vat="-230.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-rep-v.xml", "ZAK-REP-V"),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
        odliczenie=odliczenie, przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert wynik.wpis_id is None
    prawo, k_43 = conn_uslugi.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()
    assert prawo == "pelne"
    assert Decimal(k_43) == Decimal("-230.00")


@pytest.mark.parametrize("powod", ["reprezentacja", "pominieta"])
def test_zwiekszenie_do_oryginalu_nie_kosztowego_odmawia(conn_uslugi, cfg, kontekst, tmp_path, powod):
    """Korekta +200,00 zł netto do oryginału, który jest reprezentacją albo został pominięty, nie wchodzi do kosztu
    po cichu: odmowa z drogą i bez wpisu KPiR. Koszt oryginału w KPiR wynosi 0,00 zł, więc +200,00 zł byłoby nowym kosztem."""
    _remanenty(conn_uslugi)
    oryginal = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-NK", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00",
        reprezentacja=1 if powod == "reprezentacja" else 0,
    )
    if powod == "pominieta":
        conn_uslugi.execute(
            "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'test')", (oryginal,)
        )
        conn_uslugi.commit()
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-NK", netto="200.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, f"kor-nk-{powod}.xml", "ZAK-NK"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
            przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.korekta_zwieksza_oryginal_nie_kosztem"
    assert _wpis_korekty(conn_uslugi, korekta) is None


def test_zwiekszenie_oznaczone_jako_reprezentacja_przechodzi(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta +200,00 zł do reprezentacji sama oznaczona jako reprezentacja zeruje koszt, więc nie jest odmawiana."""
    _remanenty(conn_uslugi)
    _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-NR", netto="1000.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00", reprezentacja=1,
    )
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-NR", netto="200.00", rodzaj_faktury="KOR", reprezentacja=1,
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-nr.xml", "ZAK-NR"),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
        przyczyna_korekty="pozostale", kontekst=kontekst,
    )

    assert wynik.faktura_zakupu_id == korekta


def test_korekta_tylko_vat_pominieta_odmawia_i_zostawia_slad(conn_uslugi, cfg, kontekst, tmp_path):
    """Korekta pominięta (`ksef pomin`) nie wchodzi do rejestru VAT ani do `zaksiegowana`, także gdy oryginał nie był
    kosztem. Odmowa tym samym kodem co tor zwykły, a w dzienniku zostaje wpis `.nieudana`. Korekta -230,00 zł VAT."""
    _remanenty(conn_uslugi)
    oryginal = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-REP-P", netto="1000.00", vat="230.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00", reprezentacja=1,
    )
    rv_model.zasilanie_zakup(conn_uslugi, oryginal, prawo_do_odliczenia="brak")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-REP-P", netto="-1000.00", vat="-230.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-rep-p.xml", "ZAK-REP-P"),
    )
    conn_uslugi.execute("INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'test')", (korekta,))
    conn_uslugi.commit()

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
            przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.faktura_zakupu_pominieta"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0
    operacje = [w["operacja"] for w in dziennik.wpisy_encji(conn_uslugi, encja="faktura_zakupu", encja_id=korekta)]
    assert "ksiegowanie_faktury_zakupu.nieudana" in operacje


def test_korekta_tylko_vat_jawny_wybor_sprzeczny_z_oryginalem_odmawia(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał z wierszem `brak` (reprezentacja). Jawne `pelne` przy korekcie VAT nie zgadza się z oryginałem:
    odmowa przed zapisem, bez wiersza rejestru dla korekty."""
    _remanenty(conn_uslugi)
    oryginal = _wstaw_fakture(
        conn_uslugi, nr_ksef="ZAK-REP-S", netto="1000.00", vat="230.00",
        data_wystawienia="2026-12-10", data_przyjecia_ksef="2026-12-10T09:00:00+00:00", reprezentacja=1,
    )
    rv_model.zasilanie_zakup(conn_uslugi, oryginal, prawo_do_odliczenia="brak")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-REP-S", netto="-1000.00", vat="-230.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-rep-s.xml", "ZAK-REP-S"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
            odliczenie="pelne", przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.prawo_korekty_rozni_sie_od_oryginalu"
    assert conn_uslugi.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)
    ).fetchone()[0] == 0


def test_potwierdzenie_zbedne_gdy_oryginal_jest_w_programie(conn_uslugi, cfg, kontekst, tmp_path):
    """Oryginał zaksięgowany w programie: potwierdzenie spoza programu jest zbędne i odmawia, bo program zna koszt sam."""
    _remanenty(conn_uslugi)
    _zaksieguj_zakup_12_2026(conn_uslugi, nr_ksef="ZAK-BLAD-W", netto="1000.00")
    korekta = _wstaw_fakture(
        conn_uslugi, nr_ksef="KOR-BLAD-W", netto="-300.00", rodzaj_faktury="KOR",
        data_wystawienia="2027-03-05", data_przyjecia_ksef="2027-03-10T08:00:00+00:00",
        data_nadania="2027-03-10T08:00:00+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "kor-blad-w.xml", "ZAK-BLAD-W"),
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn_uslugi, korekta, miesiac="2027-03", kolumna_kosztu="15",
            oryginal_spoza_programu=True, przyczyna_korekty="pozostale", kontekst=kontekst,
        )

    assert blad.value.kod == "kpir.potwierdzenie_zbedne"
    assert _wpis_korekty(conn_uslugi, korekta) is None
