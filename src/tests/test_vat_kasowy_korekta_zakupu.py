"""Korekta zakupu z ujemnym brutto na metodzie kasowej (art. 86 ust. 10e i 19a ustawy o VAT).

Liczby z werdyktu C073#2, policzone ręcznie: zakup 1230,00 zł (VAT 230,00) zapłacony w maju 2027,
korekta -615,00 zł (VAT -115,00) przyjęta w czerwcu 2027. Maj: K_42 = 1000,00 i K_43 = 230,00.
Czerwiec: K_42 = -500,00 i K_43 = -115,00, bo zakup jest zapłacony w całości. Korekta wskazuje
fakturę pierwotną w XML (NrKSeFFaKorygowanej), więc program wie, czy jest co odejmować.

Korekta niezapłaconej albo częściowo zapłaconej faktury pierwotnej nie odejmuje VAT, którego nie
odliczono (art. 86 ust. 19a zd. 2 ustawy o VAT): program odmawia JPK za jej okres."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.podatki import vat_kasowy
from eliczydlo.rejestr_vat import model as rv_model
from tests.conftest import oznacz_podmiot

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
    sciezka_xml: str = "zakup.xml",
) -> int:
    brutto = str(Decimal(netto) + Decimal(vat))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, netto_pln, data_wykonania
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'ksef', ?, ?)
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


def test_korekta_niezaplaconej_faktury_pierwotnej_odmawia_bez_odejmowania_vat(conn, tmp_path):
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata=None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_niezaplacona"
    assert _kwoty_okresu(conn, "2027-05") == []


def test_korekta_czesciowo_zaplaconej_faktury_pierwotnej_odmawia(conn, tmp_path):
    # Zapłacone 615,00 z 1230,00 zł: VAT odliczony tylko od połowy, więc całej korekty odjąć nie wolno.
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata="615.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_niezaplacona"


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
        sciezka_xml=str(tmp_path / "nie-ma-takiego.xml"),
    )
    _zakup_kasowy(conn, korekta)

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_bez_faktury"


def test_odmowa_korekty_nie_blokuje_jpk_innego_okresu(conn, tmp_path):
    # Niezapłacona faktura pierwotna blokuje tylko okres korekty (czerwiec), nie maj.
    _korekta_do_faktury_niezaplaconej(conn, tmp_path, zaplata=None)

    assert _kwoty_okresu(conn, "2027-05") == []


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
