"""Korekta zakupu z ujemnym brutto na metodzie kasowej (art. 86 ust. 10e i 19a ustawy o VAT).

Liczby z werdyktu C073#2, policzone ręcznie: zakup 1230,00 zł (VAT 230,00) zapłacony w maju 2027,
korekta -615,00 zł (VAT -115,00) przyjęta w czerwcu 2027. Maj: K_42 = 1000,00 i K_43 = 230,00.
Czerwiec: K_42 = -500,00 i K_43 = -115,00, bo zakup jest zapłacony w całości. Korekta wskazuje
fakturę pierwotną w XML (NrKSeFFaKorygowanej), więc program wie, czy jest co odejmować.

Korekta niezapłaconej albo częściowo zapłaconej faktury pierwotnej nie odejmuje VAT, którego nie
odliczono (art. 86 ust. 19a ustawy o VAT): zapłaty idą najpierw na należność po korekcie, a odejmuje
się tylko ich część ponad nią. JPK za ten okres powstaje."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.podatki import vat_kasowy
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7k import _zapisz_config
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_DOSTAWCY = "1112223344"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _xml_korekty(katalog: Path, nazwa: str, nr_ksef_korygowanej: str | None) -> str:
    """XML korekty FA(3) z samym `DaneFaKorygowanej`, tyle ile program czyta przy metodzie kasowej.
    `None` daje korektę bez wskazania faktury pierwotnej."""
    korygowana = (
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_korygowanej}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        if nr_ksef_korygowanej is not None
        else ""
    )
    sciezka = katalog / nazwa
    sciezka.write_text(
        f'<Faktura xmlns="{_NS_MAIN}"><Fa><RodzajFaktury>KOR</RodzajFaktury>{korygowana}</Fa></Faktura>',
        encoding="utf-8",
    )
    return str(sciezka)


def _faktura(
    conn,
    *,
    nr: str,
    data: str,
    netto: str,
    vat: str,
    data_nadania: str,
    sciezka_xml: str | None = None,
) -> int:
    # Domyślnie zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    if sciezka_xml is None:
        sciezka_xml = plik_xml_zakupu(conn, f"KSEF-{nr}")
    brutto = str(Decimal(netto) + Decimal(vat))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, netto_pln, data_wykonania, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'ksef', ?, ?, 'ok')
        """,
        (
            f"KSEF-{nr}", f"FV/{nr}", NIP_DOSTAWCY, data, data_nadania, data_nadania, data_nadania,
            netto, vat, brutto, sciezka_xml, netto, data,
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _zakup_kasowy(conn, faktura_id: int) -> None:
    rv_model.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE rejestr_vat_zakup SET kasowa = 1 WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()


def _kwoty_okresu(conn, okres: str) -> list[dict]:
    return [kwoty for _wiersz, kwoty in vat_kasowy.zakupy_okresu(conn, okres)]


def test_korekta_zmniejsza_odliczenie_w_okresie_przyjecia(conn, tmp_path):
    zakup = _faktura(
        conn, nr="C073-1", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-2", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-2.xml", "KSEF-C073-1"),
    )
    _zakup_kasowy(conn, korekta)

    assert _kwoty_okresu(conn, "2027-05") == [
        {"k_42": Decimal("1000.00"), "k_43": Decimal("230.00")}
    ]
    assert _kwoty_okresu(conn, "2027-06") == [
        {"k_42": Decimal("-500.00"), "k_43": Decimal("-115.00")}
    ]


def test_korekta_zakupu_ze_zaplatami_odmawia(conn):
    zakup = _faktura(
        conn, nr="C073-3", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-4", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
    )
    _zakup_kasowy(conn, korekta)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-06-20', '-615.00')",
        (korekta,),
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_zaplata"


def _korekta_zakupu_minus_123(conn, tmp_path, nr: str) -> int:
    """Korekta zakupu -123,00 zł (netto -100,00, VAT -23,00) z czerwca 2027 na metodzie kasowej. Zwraca id korekty."""
    korygowana = _faktura(
        conn, nr=f"{nr}-FV", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    korekta = _faktura(
        conn, nr=nr, data="2027-06-15", netto="-100.00", vat="-23.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, f"{nr}.xml", f"KSEF-{nr}-FV"),
    )
    _zakup_kasowy(conn, korygowana)
    _zakup_kasowy(conn, korekta)
    return korekta


def test_zwrot_od_dostawcy_za_korekte_zakupu_nie_jest_nadplata(conn, tmp_path):
    """Dostawca zwraca 123,00 zł za korektę -123,00 zł: wpływ z wyciągu przypisuje się do korekty. Zwrot ma
    wielkość jej wartości, więc jej nie przekracza. Przed poprawką program mierzył go z dodatnim brutto
    i odmawiał (0 + 123 > -123), więc rozliczenie zwrotu nie dawało się zapisać."""
    korekta = _korekta_zakupu_minus_123(conn, tmp_path, "C073-7")

    assert vat_kasowy.przekroczenie_brutto(conn, "zakup", korekta, Decimal("123.00")) is None


def test_drugi_zwrot_za_korekte_zakupu_przekracza_jej_wartosc(conn, tmp_path):
    """Ręczny zwrot 123,00 zł już jest; drugi taki sam przekroczyłby wartość korekty 123,00 zł i jest odmową."""
    korekta = _korekta_zakupu_minus_123(conn, tmp_path, "C073-8")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-06-20', '-123.00')",
        (korekta,),
    )
    conn.commit()

    komunikat = vat_kasowy.przekroczenie_brutto(conn, "zakup", korekta, Decimal("123.00"))

    assert komunikat is not None and "przekroczy wartość korekty" in komunikat


def _korekta_do_faktury_niezaplaconej(conn, tmp_path, *, zaplata: str | None) -> int:
    """Zakup 1230,00 zł z maja 2027 (opcjonalnie z jedną zapłatą) i korekta -615,00 zł z czerwca,
    wskazująca ten zakup w XML. Zwraca id korekty."""
    zakup = _faktura(
        conn, nr="C073-5", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    if zaplata is not None:
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
            "VALUES (?, '2027-05-20', ?)",
            (zakup, zaplata),
        )
        conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-6", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-6.xml", "KSEF-C073-5"),
    )
    _zakup_kasowy(conn, korekta)
    return korekta


def test_korekta_niezaplaconej_faktury_pierwotnej_nie_odejmuje_vat_i_nie_zatrzymuje_jpk(conn, tmp_path):
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata=None)

    assert _kwoty_okresu(conn, "2027-05") == []
    assert _kwoty_okresu(conn, "2027-06") == []


def test_zaplata_rowna_naleznosci_po_korekcie_nie_ma_czego_zmniejszac(conn, tmp_path):
    # Zapłacone 615,00 z 1230,00 zł, korekta -615,00 zł: należność po korekcie to 615,00 zł i jest zapłacona.
    # Odliczenie 115,00 zł z maja jest tym, które przysługuje, więc czerwiec niczego nie odejmuje.
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata="615.00")

    assert _kwoty_okresu(conn, "2027-05") == [{"k_42": Decimal("500.00"), "k_43": Decimal("115.00")}]
    assert _kwoty_okresu(conn, "2027-06") == []


def test_zaplata_ponad_naleznosc_po_korekcie_zmniejsza_tylko_nadwyzke(conn, tmp_path):
    # Zapłacone 984,00 z 1230,00 zł (VAT 184,00). Po korekcie należność to 615,00 zł, nadwyżka 369,00 zł, w niej
    # VAT 69,00 i netto 300,00. Razem zostaje 115,00 zł VAT, czyli VAT od 615,00 zł.
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata="984.00")

    assert _kwoty_okresu(conn, "2027-05") == [{"k_42": Decimal("800.00"), "k_43": Decimal("184.00")}]
    assert _kwoty_okresu(conn, "2027-06") == [{"k_42": Decimal("-300.00"), "k_43": Decimal("-69.00")}]


def test_druga_korekta_tej_samej_faktury_liczy_naleznosc_po_pierwszej(conn, tmp_path):
    # Zakup 1230,00 zł, zapłata 615,00 zł w maju, korekty -615,00 zł (czerwiec) i -123,00 zł (lipiec). Po pierwszej
    # należność to 615,00 zł, po drugiej 492,00 zł, więc nadwyżka 123,00 zł (VAT 23,00) powstaje dopiero w lipcu.
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata="615.00")
    druga = _faktura(
        conn, nr="C073-7", data="2027-07-15", netto="-100.00", vat="-23.00",
        data_nadania="2027-07-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-7.xml", "KSEF-C073-5"),
    )
    _zakup_kasowy(conn, druga)

    assert _kwoty_okresu(conn, "2027-06") == []
    assert _kwoty_okresu(conn, "2027-07") == [{"k_42": Decimal("-100.00"), "k_43": Decimal("-23.00")}]


def test_korekta_bez_wskazania_faktury_pierwotnej_odmawia(conn, tmp_path):
    zakup = _faktura(
        conn, nr="C073-7", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-8", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-8.xml", None),
    )
    _zakup_kasowy(conn, korekta)

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"


def test_korekta_bez_pliku_xml_odmawia(conn, tmp_path):
    zakup = _faktura(
        conn, nr="C073-9", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-10", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-10.xml", "KSEF-C073-9"),
    )
    _zakup_kasowy(conn, korekta)
    # Plik korekty znika dopiero po zasileniu: zakupy okresu nie mają z czego odczytać faktury pierwotnej.
    (tmp_path / "C073-10.xml").unlink()

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"


def test_zasilanie_korekty_bez_pliku_xml_odmawia(conn, tmp_path):
    """Zakup z KSeF bez pliku XML nie dostaje wiersza rejestru: bez XML nie wiadomo, czy metoda kasowa, więc
    zasilanie odmawia kodem i nie zapisuje nic. Bez tej odmowy błąd wychodził dopiero w zakupach okresu."""
    korekta = _faktura(
        conn, nr="C073-11", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=str(tmp_path / "nie-ma-takiego.xml"),
    )

    with pytest.raises(VatJpkError) as blad:
        _zakup_kasowy(conn, korekta)

    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def _xml_korekty_zbiorczej(katalog: Path, nazwa: str, numery: list[str | None]) -> str:
    """XML korekty FA(3) zbiorczej: jeden `DaneFaKorygowanej` na fakturę. `None` to faktura spoza KSeF (NrKSeFN)."""
    korygowane = "".join(
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        if nr is not None
        else "<DaneFaKorygowanej><NrFaKorygowanej>FV/SPOZA</NrFaKorygowanej><NrKSeFN>1</NrKSeFN></DaneFaKorygowanej>"
        for nr in numery
    )
    sciezka = katalog / nazwa
    sciezka.write_text(
        f'<Faktura xmlns="{_NS_MAIN}"><Fa><RodzajFaktury>KOR</RodzajFaktury>{korygowane}</Fa></Faktura>',
        encoding="utf-8",
    )
    return str(sciezka)


def test_korekta_faktury_pierwotnej_bez_metody_kasowej_nie_wymaga_zaplaty(conn, tmp_path):
    # Pierwotna zakupiona bez metody kasowej (kasowa = 0): VAT odliczony już przy wpływie faktury, więc zapłata
    # nie jest warunkiem. Korekta na metodzie kasowej nabywcy zmniejsza odliczenie w czerwcu, bez odmowy.
    # Ręcznie: korekta netto −500,00 zł, VAT −115,00 zł.
    zakup = _faktura(
        conn, nr="C073-11", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    rv_model.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="pelne")
    korekta = _faktura(
        conn, nr="C073-12", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-12.xml", "KSEF-C073-11"),
    )
    _zakup_kasowy(conn, korekta)

    assert _kwoty_okresu(conn, "2027-06") == [{"k_42": Decimal("-500.00"), "k_43": Decimal("-115.00")}]


def test_zaplata_po_okresie_korekty_przenosi_zmniejszenie_na_okres_zaplaty(conn, tmp_path):
    # Pierwotna 1230,00 zł (VAT 230,00) zapłacona 10 lipca, korekta −615,00 zł w czerwcu (netto −500, VAT −115).
    # Zapłaty liczą się do końca okresu korekty: w czerwcu nic nie zapłacono, więc zmniejszenie wchodzi w lipcu,
    # razem z zapłatą (+230,00 za zapłatę, −115,00 za korektę).
    zakup = _faktura(
        conn, nr="C073-13", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-07-10', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-14", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-14.xml", "KSEF-C073-13"),
    )
    _zakup_kasowy(conn, korekta)

    assert _kwoty_okresu(conn, "2027-06") == []
    assert _kwoty_okresu(conn, "2027-07") == [
        {"k_42": Decimal("1000.00"), "k_43": Decimal("230.00")},
        {"k_42": Decimal("-500.00"), "k_43": Decimal("-115.00")},
    ]


def test_korekta_zbiorcza_sprawdza_kazda_fakture_pierwotna(conn, tmp_path):
    # Dwie faktury kasowe: pierwsza zapłacona w całości, druga nie. Kontrola samej pierwszej przepuściłaby
    # całą korektę (K_43 −115,00 zł), także część za drugą fakturę, od której nic nie odliczono.
    pierwsza = _faktura(
        conn, nr="C073-15", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (pierwsza,),
    )
    conn.commit()
    _zakup_kasowy(conn, pierwsza)
    druga = _faktura(
        conn, nr="C073-16", data="2027-05-12", netto="1000.00", vat="230.00",
        data_nadania="2027-05-12T10:00:05+00:00",
    )
    _zakup_kasowy(conn, druga)
    korekta = _faktura(
        conn, nr="C073-17", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty_zbiorczej(tmp_path, "C073-17.xml", ["KSEF-C073-15", "KSEF-C073-16"]),
    )
    _zakup_kasowy(conn, korekta)

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_zbiorcza_niezaplacona"


def test_korekta_zbiorcza_niezaplaconych_faktur_nie_zatrzymuje_jpk(conn, tmp_path):
    # Żadna z dwóch faktur nie jest zapłacona: nic nie odliczono, więc każdy podział korekty daje zero. W lipcu obie
    # są zapłacone w całości (2460,00 zł), więc zmniejszenie to cała korekta, też niezależnie od podziału.
    zakupy = []
    for nr in ("C073-22", "C073-23"):
        zakup = _faktura(
            conn, nr=nr, data="2027-05-10", netto="1000.00", vat="230.00",
            data_nadania="2027-05-10T10:00:05+00:00",
        )
        _zakup_kasowy(conn, zakup)
        zakupy.append(zakup)
    korekta = _faktura(
        conn, nr="C073-24", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty_zbiorczej(tmp_path, "C073-24.xml", ["KSEF-C073-22", "KSEF-C073-23"]),
    )
    _zakup_kasowy(conn, korekta)
    assert _kwoty_okresu(conn, "2027-06") == []

    conn.executemany(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-07-20', '1230.00')",
        [(zakup,) for zakup in zakupy],
    )
    conn.commit()

    assert _kwoty_okresu(conn, "2027-07")[-1] == {"k_42": Decimal("-500.00"), "k_43": Decimal("-115.00")}
    assert _kwoty_okresu(conn, "2027-08") == []


def test_korekta_zbiorcza_zaplaconych_faktur_przechodzi_a_spoza_ksef_odmawia(conn, tmp_path):
    # Obie faktury zapłacone w maju: korekta zbiorcza przechodzi w czerwcu jako jedna kwota. Gdy jedna z faktur
    # korygowanych jest spoza KSeF (bez NrKSeFFaKorygowanej), program nie zna jej zapisu VAT i odmawia.
    for nr, zaplata in (("C073-18", "1230.00"), ("C073-19", "1230.00")):
        zakup = _faktura(
            conn, nr=nr, data="2027-05-10", netto="1000.00", vat="230.00",
            data_nadania="2027-05-10T10:00:05+00:00",
        )
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
            "VALUES (?, '2027-05-20', ?)",
            (zakup, zaplata),
        )
        conn.commit()
        _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-20", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty_zbiorczej(tmp_path, "C073-20.xml", ["KSEF-C073-18", "KSEF-C073-19"]),
    )
    _zakup_kasowy(conn, korekta)
    assert _kwoty_okresu(conn, "2027-06") == [{"k_42": Decimal("-500.00"), "k_43": Decimal("-115.00")}]

    spoza = _faktura(
        conn, nr="C073-21", data="2027-06-16", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-16T10:00:05+00:00",
        sciezka_xml=_xml_korekty_zbiorczej(tmp_path, "C073-21.xml", ["KSEF-C073-18", None]),
    )
    _zakup_kasowy(conn, spoza)

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"
    # Odmowa dotyczy okresu korekty; następny miesiąc bez zapłat ma pusty wynik, a nie ta sama odmowa.
    assert _kwoty_okresu(conn, "2027-07") == []


@pytest.fixture
def cfg(tmp_path: Path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


def _zbiorcza_korekta(conn, tmp_path, nr_korekty: str) -> tuple[int, int, int]:
    """Dwie faktury kasowe: pierwsza 1230,00 zł zapłacona w całości w maju, druga niezapłacona. Korekta zbiorcza
    -615,00 zł (netto -500,00, VAT -115,00) w czerwcu, bez podziału w XML. Zwraca (pierwsza, druga, korekta)."""
    pierwsza = _faktura(
        conn, nr="C073-25", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (pierwsza,),
    )
    conn.commit()
    _zakup_kasowy(conn, pierwsza)
    druga = _faktura(
        conn, nr="C073-26", data="2027-05-12", netto="1000.00", vat="230.00",
        data_nadania="2027-05-12T10:00:05+00:00",
    )
    _zakup_kasowy(conn, druga)
    korekta = _faktura(
        conn, nr=nr_korekty, data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty_zbiorczej(tmp_path, f"{nr_korekty}.xml", ["KSEF-C073-25", "KSEF-C073-26"]),
    )
    _zakup_kasowy(conn, korekta)
    return pierwsza, druga, korekta


def test_podzial_korekty_zbiorczej_liczy_kazda_fakture_osobno(conn, tmp_path):
    # Podział 246,00 zł na zapłaconą fakturę i 369,00 zł na niezapłaconą. Odlicza się tylko zapłacona część:
    # 246,00 zł brutto = netto 200,00 zł (500 × 246 / 615) i VAT 46,00 zł (115 × 246 / 615). Czerwiec: K_42 = -200,00, K_43 = -46,00.
    pierwsza, druga, korekta = _zbiorcza_korekta(conn, tmp_path, "C073-27")
    conn.executemany(
        "INSERT INTO podzial_korekty_zakupu (korekta_faktura_zakupu_id, faktura_zakupu_id, kwota_brutto) "
        "VALUES (?, ?, ?)",
        [(korekta, pierwsza, "246.00"), (korekta, druga, "369.00")],
    )
    conn.commit()

    assert _kwoty_okresu(conn, "2027-06") == [{"k_42": Decimal("-200.00"), "k_43": Decimal("-46.00")}]


def test_podziel_korekte_odmawia_sumy_innej_niz_kwota_korekty(conn, tmp_path, cfg):
    _pierwsza, druga, korekta = _zbiorcza_korekta(conn, tmp_path, "C073-28")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.podziel_korekte_zakupu(
            cfg, conn, kontekst=kontekst_testowy(), korekta_id=korekta,
            czesci=f"{_pierwsza}=246.00;{druga}=368.99",
        )
    assert blad.value.kod == "podatki.vat_kasowy_podzial"
    assert conn.execute("SELECT COUNT(*) FROM podzial_korekty_zakupu").fetchone()[0] == 0


def test_podziel_korekte_odmawia_faktury_spoza_korekty(conn, tmp_path, cfg):
    _pierwsza, _druga, korekta = _zbiorcza_korekta(conn, tmp_path, "C073-29")
    obca = _faktura(
        conn, nr="C073-30", data="2027-05-11", netto="100.00", vat="23.00",
        data_nadania="2027-05-11T10:00:05+00:00",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.podziel_korekte_zakupu(
            cfg, conn, kontekst=kontekst_testowy(), korekta_id=korekta,
            czesci=f"{obca}=615.00",
        )
    assert blad.value.kod == "podatki.vat_kasowy_podzial"


def test_podziel_korekte_zapisuje_podzial_zastepuje_poprzedni_i_zostawia_dziennik(conn, tmp_path, cfg):
    pierwsza, druga, korekta = _zbiorcza_korekta(conn, tmp_path, "C073-31")
    uslugi_vat_kasowy.podziel_korekte_zakupu(
        cfg, conn, kontekst=kontekst_testowy(), korekta_id=korekta,
        czesci=f"{pierwsza}=246.00;{druga}=369.00",
    )
    uslugi_vat_kasowy.podziel_korekte_zakupu(
        cfg, conn, kontekst=kontekst_testowy(), korekta_id=korekta,
        czesci=f"{pierwsza}=123.00;{druga}=492.00",
    )

    wiersze = conn.execute(
        "SELECT faktura_zakupu_id, kwota_brutto FROM podzial_korekty_zakupu "
        "WHERE korekta_faktura_zakupu_id = ? ORDER BY faktura_zakupu_id",
        (korekta,),
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(pierwsza, "123.00"), (druga, "492.00")]
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'podzial_korekty_zakupu'"
    ).fetchone()[0] == 2


def test_korekta_bez_faktury_pierwotnej_odmawia_w_okresie_zaplaty_tego_dostawcy(conn, tmp_path):
    # Uwaga R175#2: korekta czerwcowa bez NrKSeFFaKorygowanej, faktura pierwotna 1230,00 zł (netto 1000,00, VAT 230,00)
    # zapłacona 10.07.2027. Czerwiec odmawia już wcześniej. Lipiec dawał K_42 1000,00 i K_43 230,00 bez zmniejszenia
    # i bez komunikatu, a korekta (ręcznie: netto -500,00, VAT -115,00) znikała. Teraz lipiec odmawia.
    zakup = _faktura(
        conn, nr="C073-25", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-07-10', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-26", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-26.xml", None),
    )
    _zakup_kasowy(conn, korekta)

    with pytest.raises(NieprawidloweDaneError) as blad_czerwca:
        vat_kasowy.zakupy_okresu(conn, "2027-06")
    assert blad_czerwca.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"
    with pytest.raises(NieprawidloweDaneError) as blad_lipca:
        vat_kasowy.zakupy_okresu(conn, "2027-07")
    assert blad_lipca.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"
    assert "nie wskazuje faktury korygowanej" in str(blad_lipca.value)


def test_korekta_z_faktura_spoza_bazy_nazywa_przyczyne_w_okresie_zaplaty(conn, tmp_path):
    # Korekta czerwcowa wskazuje NrKSeF faktury, której nie ma w bazie. Lipcowa zapłata tego dostawcy odmawia, a komunikat
    # mówi, czego brakuje (zero faktur o tym numerze), zamiast powtarzać, że korekta nie wskazuje faktury.
    zakup = _faktura(
        conn, nr="C073-35", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-07-10', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-36", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-36.xml", "NIEZNANY-KSEF-0001"),
    )
    _zakup_kasowy(conn, korekta)

    with pytest.raises(NieprawidloweDaneError) as blad_lipca:
        vat_kasowy.zakupy_okresu(conn, "2027-07")
    assert "a takich faktur w bazie jest 0" in str(blad_lipca.value)
    assert "nie wskazuje faktury" not in str(blad_lipca.value)


def test_faktura_wystawiona_po_korekcie_nie_zatrzymuje_jpk_w_okresie_jej_zaplaty(conn, tmp_path):
    # Korekta czerwcowa 15.06 bez wskazania faktury pierwotnej. Faktura tego dostawcy wystawiona 20.06, czyli po korekcie,
    # zapłacona 10.07 na metodzie kasowej. Korekty nie może korygować faktury, która jeszcze nie istniała, więc ta zapłata
    # nie należy do korekty. Przed poprawką lipiec odmawiał przez tę zapłatę. Teraz przechodzi, a jej zapłata wchodzi
    # do lipca jako jedna pozycja. Faktura sprzed korekty w tym samym układzie nadal odmawia (test wyżej).
    korekta = _faktura(
        conn, nr="C073-30", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "C073-30.xml", None),
    )
    _zakup_kasowy(conn, korekta)
    po_korekcie = _faktura(
        conn, nr="C073-31", data="2027-06-20", netto="1000.00", vat="230.00",
        data_nadania="2027-06-20T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-07-10', '1230.00')",
        (po_korekcie,),
    )
    conn.commit()
    _zakup_kasowy(conn, po_korekcie)

    # Zapłacone w całości 1230,00 zł: netto 1000,00 i VAT 230,00 wchodzą do lipca jako jedna pozycja.
    assert _kwoty_okresu(conn, "2027-07") == [{"k_42": Decimal("1000.00"), "k_43": Decimal("230.00")}]


def test_korekta_spoza_ksef_wskazana_przez_podzial_zmniejsza_vat(conn, tmp_path, cfg):
    # Zakup 1230,00 zł (netto 1000,00, VAT 230,00) zapłacony w całości w maju, faktura pierwotna spoza KSeF. Korekta
    # w czerwcu bez NrKSeFFaKorygowanej: -123,00 zł (netto -100,00, VAT -23,00). Ręcznie: po korekcie należność to
    # 1230,00 − 123,00 = 1107,00 zł, zapłacono 1230,00 zł, więc 123,00 zł ponad nią i cała korekta się zmniejsza.
    # Odlicza się VAT do zmniejszenia 23,00 zł. Przed wskazaniem faktury program odmawia, a po podziale 123,00 zł
    # na tę fakturę daje w czerwcu K_42 −100,00 i K_43 −23,00.
    zakup = _faktura(
        conn, nr="C073-35", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-36", data="2027-06-15", netto="-100.00", vat="-23.00",
        data_nadania="2027-06-15T10:00:05+00:00",
        sciezka_xml=_xml_korekty_zbiorczej(tmp_path, "C073-36.xml", [None]),
    )
    _zakup_kasowy(conn, korekta)

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")
    assert blad.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"

    uslugi_vat_kasowy.podziel_korekte_zakupu(
        cfg, conn, kontekst=kontekst_testowy(), korekta_id=korekta, czesci=f"{zakup}=123.00",
    )
    assert _kwoty_okresu(conn, "2027-06") == [{"k_42": Decimal("-100.00"), "k_43": Decimal("-23.00")}]
