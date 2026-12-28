"""Teka dla księgowej (`uslugi.teka`) — ZIP miesiąca bez sieci.

Teka jest zbieraniem dowodów: faktury PDF+XML, rejestry VAT CSV i
wygenerowany wcześniej JPK_V7M za okres. Testy pilnują TRZECH rzeczy,
które łatwo zepsuć cichą zmianą: granicy okresu (listopad nie miesza się
do grudnia), braków (faktura bez pliku i brak JPK wypadają na listę, nie
poza tekę) i wpisu w `dziennik_zdarzen`, który opisuje ZAWARTOŚĆ teki
wraz z brakami — ciche pominięcie wyglądałoby w biurze jak kompletny
miesiąc.
"""

from __future__ import annotations

import hashlib
import sqlite3
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import dekretacja, model, osoba, plan_kont
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import teka as uslugi_teka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
        },
    )


def _plik_faktury(tmp_path: Path, nazwa: str, tresc: bytes) -> str:
    sciezka = tmp_path / nazwa
    sciezka.write_bytes(tresc)
    return str(sciezka)


def _dodaj_fakture(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str,
    rok: int,
    nr_w_roku: int,
    data: str,
    z_plikami: bool = True,
) -> int:
    sciezka_xml = (
        _plik_faktury(tmp_path, f"{numer.replace('/', '_')}.xml", b"<FA3>xml</FA3>")
        if z_plikami
        else None
    )
    sciezka_pdf = (
        _plik_faktury(tmp_path, f"{numer.replace('/', '_')}.pdf", b"%PDF-1.4")
        if z_plikami
        else None
    )
    id_faktury = int(
        conn.execute(
            """
            INSERT INTO faktura_sprzedazy
                (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
                 nabywca_adres, netto, vat, brutto, status, nr_ksef,
                 sciezka_xml, sciezka_pdf)
            VALUES (?, ?, ?, ?, '2222222222', 'Nabywca Sp. z o.o.',
                    'ul. Testowa 1', '1000.00', '230.00', '1230.00', 'przyjeta',
                    '62850123-20261207-01234567890123456', ?, ?)
            """,
            (numer, rok, nr_w_roku, data, sciezka_xml, sciezka_pdf),
        ).lastrowid
        or 0
    )
    conn.execute(
        """
        INSERT INTO rejestr_vat_sprzedaz
            (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta,
             dowod_sprzedazy, data_wystawienia, k_19, k_20)
        VALUES (?, ?, '2222222222', 'Nabywca Sp. z o.o.', ?, ?, '1000.00', '230.00')
        """,
        (data[:7], id_faktury, numer, data),
    )
    conn.commit()
    return id_faktury


def _dodaj_zakup(conn: sqlite3.Connection, *, okres: str, numer: str, sciezka_xml: Path) -> int:
    id_zakupu = int(
        conn.execute(
            """
            INSERT INTO faktura_zakupu
                (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
                 data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta,
                 sciezka_xml, status_walidacji_xsd, status_ksiegowania,
                 sprzedawca_nip, sprzedawca_nazwa)
            VALUES (?, ?, ?, ?, ?, ?, 100.00, 23.00, 123.00, 'PLN', ?,
                    'ok', 'zaksiegowana', '2222222222', 'Dostawca')
            """,
            (f"62850123-{okres.replace('-', '')}-{numer}", numer, f"{okres}-10",
             f"{okres}-10", f"{okres}-10", f"{okres}-10", str(sciezka_xml)),
        ).lastrowid
        or 0
    )
    conn.execute(
        """
        INSERT INTO rejestr_vat_zakup
            (okres, faktura_zakupu_id, nazwa_dostawcy, dowod_zakupu, data_zakupu,
             k_40, k_42)
        VALUES (?, ?, 'Dostawca', ?, ?, '100.00', '123.00')
        """,
        (okres, id_zakupu, numer, f"{okres}-10"),
    )
    conn.commit()
    return id_zakupu


def _dodaj_deklaracje(conn: sqlite3.Connection, *, okres: str, sciezka_xml: str) -> None:
    conn.execute(
        """
        INSERT INTO jpk_v7m_deklaracja
            (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny,
             p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego,
             p_62_do_przeniesienia)
        VALUES (?, ?, '1000.00', '230.00', '23.00', '207.00', '0.00', '0.00')
        """,
        (okres, sciezka_xml),
    )
    conn.commit()


@pytest.fixture
def grudzien(conn: sqlite3.Connection, tmp_path: Path) -> dict[str, object]:
    """Dwa okresy obok siebie: grudzień kompletny, listopad bez JPK.
    Teka za grudzień nie ma prawa wyjąć listopada i odwrotnie."""
    id_grudzien = _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/12/1", rok=2026, nr_w_roku=1, data="2026-12-05"
    )
    _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/11/1", rok=2026, nr_w_roku=2, data="2026-11-20"
    )
    xml_grudzien = tmp_path / "FZ_2026_12_1.xml"
    xml_grudzien.write_bytes(b"<Faktura>zakup grudzien</Faktura>")
    xml_listopad = tmp_path / "FZ_2026_11_1.xml"
    xml_listopad.write_bytes(b"<Faktura>zakup listopad</Faktura>")
    id_zakupu_grudzien = _dodaj_zakup(
        conn, okres="2026-12", numer="FZ/2026/12/1", sciezka_xml=xml_grudzien
    )
    _dodaj_zakup(conn, okres="2026-11", numer="FZ/2026/11/1", sciezka_xml=xml_listopad)
    jpk = tmp_path / "JPK_V7M_2026-12.xml"
    jpk.write_bytes(b"<JPK_V7M>grudzien</JPK_V7M>")
    _dodaj_deklaracje(conn, okres="2026-12", sciezka_xml=str(jpk))
    return {"id_grudzien": id_grudzien, "id_zakupu_grudzien": id_zakupu_grudzien, "jpk": jpk}


def test_teka_zawiera_wlasciwy_okres_i_zostawia_wpis(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object]
) -> None:
    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )
    assert wynik.braki == ()
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        nazwy = teka.namelist()
        assert nazwy == [
            "faktury/FV_2026_12_1.xml",
            "faktury/FV_2026_12_1.pdf",
            f"faktury-zakupu/zakup-{grudzien['id_zakupu_grudzien']}-FZ_2026_12_1.xml",
            "rejestry/rejestr-vat-sprzedaz-2026-12.csv",
            "rejestry/rejestr-vat-zakup-2026-12.csv",
            "jpk/JPK_V7M_2026-12.xml",
            "spis.csv",
        ]
        spis = teka.read("spis.csv").decode("utf-8").strip().splitlines()
        assert len(spis) == 7  # nagłówek + sześć plików
        wiersz_jpk = next(
            linia
            for linia in spis
            if linia.startswith("jpk/JPK_V7M_2026-12.xml,")
        )
        assert wiersz_jpk.endswith(
            hashlib.sha256(Path(str(grudzien["jpk"])).read_bytes()).hexdigest()
        )
        csv_sprzedaz = teka.read(
            "rejestry/rejestr-vat-sprzedaz-2026-12.csv"
        ).decode("utf-8").strip().splitlines()
        assert len(csv_sprzedaz) == 2  # nagłówek + grudniowa faktura
        assert "2026-12" in csv_sprzedaz[1]
        assert "2026-11" not in csv_sprzedaz[1]
        csv_zakup = teka.read(
            "rejestry/rejestr-vat-zakup-2026-12.csv"
        ).decode("utf-8").strip().splitlines()
        assert "2026-12" in csv_zakup[1]

    wpisy = [
        str(w["operacja"])
        for w in conn.execute(
            "SELECT operacja FROM dziennik_zdarzen ORDER BY id"
        ).fetchall()
    ]
    assert wpisy == ["teka_ksiegowa"]
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'teka_ksiegowa'"
    ).fetchone()
    assert '"okres": "2026-12"' in str(wiersz["dane_po"])
    assert "FV_2026_12_1.pdf" in str(wiersz["dane_po"])


def test_listopad_ma_brak_jpk_a_nie_grudniowe_pliki(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object]
) -> None:
    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=11, kontekst=kontekst_testowy()
    )
    assert any("JPK_V7 za 2026-11" in brak for brak in wynik.braki)
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        nazwy = teka.namelist()
        assert "faktury/FV_2026_11_1.pdf" in nazwy
        assert "faktury/FV_2026_12_1.pdf" not in nazwy
        assert "rejestry/rejestr-vat-sprzedaz-2026-11.csv" in nazwy
        assert not any(n.startswith("jpk/") for n in nazwy)


def test_faktura_bez_pliku_wpada_do_brakow(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object]
) -> None:
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status)
        VALUES ('FV/2026/12/2', 2026, 3, '2026-12-18', '2222222222',
                'Nabywca Druga', 'ul. Testowa 2', '500.00', '115.00', '615.00',
                'przyjeta')
        """
    )
    conn.commit()
    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )
    assert any("FV/2026/12/2" in brak and "XML" in brak for brak in wynik.braki)
    assert any("FV/2026/12/2" in brak and "PDF" in brak for brak in wynik.braki)
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        nazwy = teka.namelist()
        assert "faktury/FV_2026_12_1.pdf" in nazwy
        assert not any("FV_2026_12_2" in n for n in nazwy)


def test_faktura_wpada_do_teki_okresu_z_rejestru_a_nie_z_daty_wystawienia(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], tmp_path: Path
) -> None:
    """Sprzedaż z 30.11, wystawiona 05.12, w CSV rejestru jest w okresie 2026-11. Teka listopada ma
    jej XML i PDF, a grudnia nie: CSV i teka opisują ten sam zbiór. Kod sprzed poprawki: teka 2026-11
    nie ma pliku (asercja na `faktury/FV_2026_11_9.xml`), a teka 2026-12 go ma."""
    _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/11/9", rok=2026, nr_w_roku=9, data="2026-12-05"
    )
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET okres = '2026-11' WHERE dowod_sprzedazy = 'FV/2026/11/9'"
    )
    conn.commit()

    listopad = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=11, kontekst=kontekst_testowy()
    )
    grudzien_wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    with zipfile.ZipFile(listopad.sciezka_zip) as teka:
        assert "faktury/FV_2026_11_9.xml" in teka.namelist()
        assert "faktury/FV_2026_11_9.pdf" in teka.namelist()
    with zipfile.ZipFile(grudzien_wynik.sciezka_zip) as teka:
        assert not any("FV_2026_11_9" in n for n in teka.namelist())


def _dodaj_zakup_niezaksiegowany(conn: sqlite3.Connection, *, numer: str, data: str, sciezka_xml: Path) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
             data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
             data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd)
        VALUES (?, ?, '1111111111', 'Dostawca', ?, ?, ?, ?, ?, '100.00', '23.00', '123.00',
                'PLN', ?, 'ok')
        """,
        (f"9999999999-{numer.replace('/', '-')}-TEKA", numer, NIP_TESTOWY, data, data, data, data, data,
         str(sciezka_xml)),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def test_niezaksiegowana_faktura_zakupu_jest_brakiem_a_pominieta_nie(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Faktura zakupu z 2026-10 bez dekretu idzie na listę braków jako `niezaksięgowana`. Pominięta z tego
    samego miesiąca (`pominiecie_faktury_zakupu`) nie idzie. Kod sprzed poprawki: lista braków nie ma żadnego
    wpisu o FV/9, więc asercja na jeden wpis pada."""
    xml_9 = tmp_path / "FZ_2026_10_9.xml"
    xml_9.write_bytes(b"<Faktura>zakup</Faktura>")
    xml_10 = tmp_path / "FZ_2026_10_10.xml"
    xml_10.write_bytes(b"<Faktura>zakup</Faktura>")
    _dodaj_zakup_niezaksiegowany(conn, numer="FV/9", data="2026-10-12", sciezka_xml=xml_9)
    id_pominietej = _dodaj_zakup_niezaksiegowany(
        conn, numer="FV/10", data="2026-10-14", sciezka_xml=xml_10
    )
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (?, 'zakup prywatny')",
        (id_pominietej,),
    )
    conn.commit()

    _, braki = uslugi_teka._wpisy_faktur_zakupu(conn, "2026-10")

    assert [b for b in braki if "FV/9" in b] == ["faktura zakupu FV/9: niezaksięgowana"]
    assert not any("FV/10" in b for b in braki)


@pytest.fixture
def spolka_2026(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "spolka.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY)
    model.otworz_okres(polaczenie, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=date(2026, 1, 1))
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=date(2026, 1, 1))
    yield polaczenie
    polaczenie.close()


def test_zakup_z_czynnym_dekretem_spolki_nie_jest_brakiem(
    spolka_2026: sqlite3.Connection, tmp_path: Path
) -> None:
    """Spółka dekretuje zakup w dzienniku, a kolumna `status_ksiegowania` zostaje `niezaksiegowana`. Zakup
    z czynnym dekretem nie idzie na listę braków. Filtr po samej kolumnie wpisałby go na listę, więc ten test
    pilnuje, że stan liczy się z dekretu. Ręcznie: zakup z 10.10.2026, brutto 1230,00 zł, dekret zatwierdzony
    nie jest storno."""
    conn = spolka_2026
    xml = plik_xml_zakupu(conn, "zakup-teka-spolka")
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'FV/2026/10/5', '1111111111', 'Dostawca sp. z o.o.', ?, '2026-10-10',
                  '2026-10-10', '2026-10-10', '2026-10-10', '1000.00', '230.00', '1230.00',
                  'PLN', ?, 'ok')
        """,
        ("9999999999-FV-2026-10-5-ABCDEF123456-Z1", NIP_TESTOWY, str(xml)),
    )
    faktura = int(cur.lastrowid or 0)
    dokument = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256,
                              sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FV/2026/10/5', '1111111111', '2026-10-10', 'hash-teka-spolka',
                'hash-teka-spolka.xml', 'ksef', 'faktura_zakupu', ?)
        """,
        (faktura,),
    ).lastrowid
    dekretacja.zadekretuj(
        conn,
        wzor=dekretacja.schemat("zakup_krajowy"),
        kwoty=dekretacja.KwotyDokumentu(
            netto=Decimal("1000.00"), vat=Decimal("230.00"), brutto=Decimal("1230.00")
        ),
        data_operacji=date(2026, 10, 10),
        data_zaksiegowania=date(2026, 10, 10),
        opis="zakup teka",
        nip="1111111111",
        nazwa_kontrahenta="Dostawca sp. z o.o.",
        dokument_id=int(dokument or 0),
        termin=date(2026, 10, 24),
        konta={"koszt": "402"},
    )
    conn.commit()
    assert conn.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (faktura,)
    ).fetchone()[0] == "niezaksiegowana"

    _, braki = uslugi_teka._wpisy_faktur_zakupu(conn, "2026-10")

    assert not any("FV/2026/10/5" in b for b in braki)


def test_zly_miesiac_odmawia(conn: sqlite3.Connection, cfg: Konfiguracja) -> None:
    for miesiac in (0, 13):
        with pytest.raises(NieprawidloweDaneError):
            uslugi_teka.zbuduj_teke_ksiegowa(
                cfg, conn, rok=2026, miesiac=miesiac, kontekst=kontekst_testowy()
            )


def test_deklaracja_bez_pliku_na_dysku_wpada_do_brakow(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object]
) -> None:
    Path(str(grudzien["jpk"])).unlink()
    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )
    assert any("JPK_V7M za 2026-12" in brak for brak in wynik.braki)
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        assert "jpk/JPK_V7M_2026-12.xml" not in teka.namelist()


def test_teka_kwartalnika_niesie_jpk_v7k(conn: sqlite3.Connection, tmp_path: Path) -> None:
    plik = tmp_path / "JPK_V7K_2027-05.xml"
    plik.write_bytes(b"<JPK_V7K>maj</JPK_V7K>")
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2027-05', 0, ?)",
        (str(plik),),
    )
    conn.row_factory = sqlite3.Row

    wpis, braki = uslugi_teka._wpis_jpk(conn, "2027-05")

    assert braki == []
    assert wpis is not None and (wpis.zrodlo, wpis.rodzaj) == (plik, "JPK_V7K")
    assert uslugi_teka._wpis_jpk(conn, "2027-06")[0] is None


def test_brak_jpk_u_kwartalnika_nazywa_tylko_polecenie_v7k(conn: sqlite3.Connection) -> None:
    """Profil kwartalny od 1.01.2027 r. (bez metody kasowej): brak V7K za 2027-05 wskazuje
    `jpk v7k --okres 2027-05`, a `jpk v7m` nie pada. Przed poprawką zdanie wymieniało oba
    polecenia, a kwartalnik dostał też polecenie miesięczne."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        metoda_kasowa=False,
    )
    conn.row_factory = sqlite3.Row

    wpis, braki = uslugi_teka._wpis_jpk(conn, "2027-05")

    assert wpis is None
    assert len(braki) == 1
    assert "`jpk v7k --okres 2027-05`" in braki[0]
    assert "jpk v7m" not in braki[0]


def test_odrzucona_i_robocza_nie_wchodza_do_teki(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], tmp_path: Path
) -> None:
    """Faktura odrzucona przez KSeF i robocza maja pliki na dysku, ale nie ida do teki: faktura
    zastepcza niesie ten sam przychod. Przed poprawka obie trafialy do ZIP-a, a braki byly puste."""
    for numer, status, nr in (("FV/2026/12/7", "odrzucona", 7), ("FV/2026/12/8", "robocza", 8)):
        xml = _plik_faktury(tmp_path, f"{numer.replace('/', '_')}.xml", b"<FA3>x</FA3>")
        pdf = _plik_faktury(tmp_path, f"{numer.replace('/', '_')}.pdf", b"%PDF-1.4")
        conn.execute(
            """
            INSERT INTO faktura_sprzedazy
                (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
                 nabywca_adres, netto, vat, brutto, status, sciezka_xml, sciezka_pdf)
            VALUES (?, 2026, ?, '2026-12-19', '2222222222', 'Nabywca Trzecia',
                    'ul. Testowa 3', '100.00', '23.00', '123.00', ?, ?, ?)
            """,
            (numer, nr, status, xml, pdf),
        )
    conn.commit()

    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    assert len(wynik.braki) == 2
    assert any("FV/2026/12/7" in brak and "odrzucona" in brak for brak in wynik.braki)
    assert any("FV/2026/12/8" in brak and "robocza" in brak for brak in wynik.braki)
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        nazwy = teka.namelist()
    assert not any("FV_2026_12_7" in n or "FV_2026_12_8" in n for n in nazwy)
    assert "faktury/FV_2026_12_1.pdf" in nazwy


def test_zakup_bez_pliku_xml_wpada_do_brakow(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], tmp_path: Path
) -> None:
    """Faktura zakupu w rejestrze zakupu bez pliku XML na dysku: brak na liście i brak w ZIP-ie.
    Przed poprawką teka czytała tylko faktury sprzedaży i zakup znikał po cichu."""
    _dodaj_zakup(
        conn, okres="2026-12", numer="FZ/2026/12/2", sciezka_xml=tmp_path / "nie-ma-go.xml"
    )

    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    assert any("FZ/2026/12/2" in brak and "XML" in brak for brak in wynik.braki)
    assert not any("ścieżka w bazie pusta" in brak for brak in wynik.braki)
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        assert not any("FZ_2026_12_2" in n for n in teka.namelist())


def test_dopisek_o_pustej_sciezce_jest_tam_gdzie_sciezka_jest_pusta(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], tmp_path: Path
) -> None:
    """Dopisek "ścieżka w bazie pusta" ma być przy pustej ścieżce, a nie przy wpisanej, której pliku brak.
    Przed poprawką warunek był odwrócony (skopiowany z gałęzi faktur sprzedaży), więc dopisek był odwrotnie."""
    _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/12/3", rok=2026, nr_w_roku=3, data="2026-12-22", z_plikami=False
    )
    id_brakujacego = _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/12/4", rok=2026, nr_w_roku=4, data="2026-12-23"
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?",
        (str(tmp_path / "nie-ma-go.xml"), id_brakujacego),
    )
    _dodaj_zakup(conn, okres="2026-12", numer="FZ/2026/12/3", sciezka_xml=tmp_path / "zakup.xml")
    # Kolumna `sciezka_xml` jest NOT NULL; pusta ścieżka to '' (tak zapisuje zakup spoza KSeF, migracja 0050).
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = '' WHERE numer_faktury = 'FZ/2026/12/3'"
    )
    conn.commit()

    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    assert wynik.braki == (
        "faktura FV/2026/12/3: brak pliku XML (ścieżka w bazie pusta)",
        "faktura FV/2026/12/3: brak pliku PDF (ścieżka w bazie pusta)",
        "faktura FV/2026/12/4: brak pliku XML",
        "faktura zakupu FZ/2026/12/3: brak pliku XML (ścieżka w bazie pusta)",
    )


def test_brak_profilu_nie_zgaduje_czestotliwosci_jpk(conn: sqlite3.Connection) -> None:
    """Bez profilu na 2027-05 teka nie wie, czy podatnik jest miesięczny, czy kwartalny,
    więc wymienia oba polecenia."""
    conn.row_factory = sqlite3.Row

    wpis, braki = uslugi_teka._wpis_jpk(conn, "2027-05")

    assert wpis is None
    assert len(braki) == 1
    assert "`jpk v7m --okres 2027-05`" in braki[0]
    assert "`jpk v7k --okres 2027-05`" in braki[0]


def test_raport_kasy_i_wew_sa_w_csv_bez_brakow(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object]
) -> None:
    """Raport kasy (RO) i dokument WEW z grudnia są w CSV sprzedaży (`rejestr_vat.eksport`), więc teka nie
    zgłasza ich jako braków. Przed poprawką lista twierdziła, że CSV ich nie ma, a księgowa doliczała
    raport drugi raz."""
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, "
        "brutto, netto, podatek, k_19, k_20) "
        "VALUES ('2026-12', 'RO/2026/12/1', '2026-12-20', '23', '1230.00', '1000.00', '230.00', '1000.00', '230.00')"
    )
    conn.execute(
        "INSERT INTO rejestr_vat_wewnetrzny (okres, dowod_sprzedazy, data_zdarzenia, rodzaj, "
        "nazwa_odbiorcy, wartosc, stawka, k_19, k_20) "
        "VALUES ('2026-12', 'WEW/2026/1', '2026-12-21', 'przekazanie', 'Przyjaciel', "
        "'200.00', '23', '200.00', '46.00')"
    )
    conn.commit()
    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )
    assert wynik.braki == ()
    with zipfile.ZipFile(wynik.sciezka_zip) as teka:
        csv_sprzedaz = teka.read(
            "rejestry/rejestr-vat-sprzedaz-2026-12.csv"
        ).decode("utf-8")
    assert "RO/2026/12/1" in csv_sprzedaz
    assert "WEW/2026/1" in csv_sprzedaz


def test_sprzedaz_kasowa_wpada_do_brakow_z_opisem_czesci_z_zaplat(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], tmp_path: Path
) -> None:
    """Faktura sprzedaży na metodzie kasowej jest w CSV całą kwotą w miesiącu wystawienia, a JPK wykazuje ją
    częściami z zapłat. Lista braków mówi o tym, zamiast twierdzić, że JPK jej nie zbiera."""
    id_faktury = _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/12/9", rok=2026, nr_w_roku=9, data="2026-12-09"
    )
    conn.execute("UPDATE rejestr_vat_sprzedaz SET kasowa = 1 WHERE faktura_sprzedazy_id = ?", (id_faktury,))
    conn.commit()
    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )
    assert wynik.braki == (
        "rejestr VAT za 2026-12, sprzedaż na metodzie kasowej: CSV ma całą kwotę w miesiącu wystawienia, "
        "JPK wykazuje części z zapłat (wierszy: 1).",
    )


def test_wnt_jest_na_liscie_z_kwotami_a_wycofane_nie(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object]
) -> None:
    """WNT 43 000 zł netto w grudniu, VAT 23 % = 9 890 zł (liczone ręcznie). CSV rejestru nabyć nie ma, więc teka
    wymienia go z liczbą wierszy i kwotami. Wpis wycofany z tego samego miesiąca nie wchodzi ani do JPK, ani na listę."""
    rv_nabycie.zapisz_wnt(
        conn,
        dowod="DE-FV/2026/12/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 12, 10),
        data_wystawienia=date(2026, 12, 10),
        waluta="PLN",
        kwota=Decimal("43000.00"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    wycofany = rv_nabycie.zapisz_wnt(
        conn,
        dowod="DE-FV/2026/12/2",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 12, 11),
        data_wystawienia=date(2026, 12, 11),
        waluta="PLN",
        kwota=Decimal("5000.00"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    rv_nabycie.wycofaj_nabycie(conn, nabycie_id=wycofany.id, uzasadnienie="zła kwota")
    conn.commit()

    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    assert wynik.braki == (
        "rejestr VAT za 2026-12, WNT: w CSV rejestru ich nie ma, JPK zbiera je osobno "
        "(wierszy: 1, netto 43000,00 zł, VAT 9890,00 zł).",
    )


def test_czesc_zaplaty_za_fakture_z_innego_okresu_jest_na_liscie(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], tmp_path: Path
) -> None:
    """Faktura z listopada na metodzie kasowej, zapłacona 10.12 kwotą 615,00 zł brutto. JPK grudnia wykazuje tę część,
    CSV grudnia nie ma jej wcale, więc teka wymienia ją z liczbą wierszy."""
    id_faktury = _dodaj_fakture(
        conn, tmp_path, numer="FV/2026/11/5", rok=2026, nr_w_roku=5, data="2026-11-25"
    )
    conn.execute("UPDATE rejestr_vat_sprzedaz SET kasowa = 1 WHERE faktura_sprzedazy_id = ?", (id_faktury,))
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-12-10', '615.00')",
        (id_faktury,),
    )
    conn.commit()

    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    assert wynik.braki == (
        "rejestr VAT za 2026-12, części z zapłat metody kasowej za faktury sprzedaży z innych okresów: "
        "w CSV rejestru ich nie ma, JPK zbiera je osobno (wierszy: 1).",
    )


def test_czesci_kasowe_nieliczalne_daja_brak_zamiast_blokady_teki(
    conn: sqlite3.Connection, cfg: Konfiguracja, grudzien: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gdy części kasowej nie da się policzyć, teka nie wyrzuca wyjątku, tylko wpisuje brak z przyczyną."""

    def _nie_policzy(conn: sqlite3.Connection, okres: str) -> list[object]:
        raise NieprawidloweDaneError(
            "Faktura FV/2026/12/9 na metodzie kasowej ma kwotę w K_20.", kod="podatki.vat_kasowy_stawka"
        )

    monkeypatch.setattr("eliczydlo.podatki.vat_kasowy.wiersze_okresu", _nie_policzy)

    wynik = uslugi_teka.zbuduj_teke_ksiegowa(
        cfg, conn, rok=2026, miesiac=12, kontekst=kontekst_testowy()
    )

    assert len(wynik.braki) == 1
    assert wynik.braki[0].startswith(
        "rejestr VAT za 2026-12, części z zapłat metody kasowej: nie da się ich policzyć: "
    )
    assert "FV/2026/12/9" in wynik.braki[0]
