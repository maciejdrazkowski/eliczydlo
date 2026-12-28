"""Lista „Do zapłaty” (`uslugi.kontrahenci.do_zaplaty`): ta sama pozycja z tytułem przelewu i
komunikatem MPP w CLI, oknie i na stronie. Próg 15 000 zł i odmowa MPP bez pliku faktury."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as bank_dopasowanie
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7k import _zapisz_config
from tests.test_ksef_zakup_kurs_okres import _faktura_zakupu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def test_pozycja_powyzej_progu_niesie_tytul_z_numerem_ksef(conn):
    # Brutto 20 000,00 zł: powyżej 15 000 zł, więc na liście i z tytułem przelewu z numerem KSeF
    # (art. 108g ustawy o VAT). Plik XML nie istnieje w tym teście, więc komunikat MPP mówi, dlaczego go nie ma.
    _faktura_zakupu(conn, nr="KSEF-DUZA", netto="20000.00", data_wystawienia="2026-12-01")
    _faktura_zakupu(conn, nr="KSEF-MALA", netto="100.00", data_wystawienia="2026-12-01")

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    # Art. 108g ustawy o VAT nie ma progu, więc obie faktury są na liście. Próg 15 000 zł mówi tylko, czy sprawdzenie
    # rachunku jest obowiązkowe: 20 000 zł tak, 100 zł nie.
    assert [p.faktura.nr_ksef for p in pozycje] == ["KSEF-DUZA", "KSEF-MALA"]
    duza, mala = pozycje
    assert duza.powyzej_progu is True
    assert mala.powyzej_progu is False
    assert "KSEF-DUZA" in duza.tytul_przelewu
    assert "KSEF-MALA" in mala.tytul_przelewu
    assert duza.komunikat_mpp is not None
    assert duza.komunikat_mpp.startswith("komunikat MPP nie powstaje:")


def _faktura_spoza_ksef(conn, *, numer: str, brutto: str) -> None:
    # Wzór z `rejestr_vat.import_uslug.zapisz_fakture` (migracja 0050): sztuczny numer
    # POZA-KSEF w `nr_ksef` i pusty XML. Lista bierze tylko dostawców z polskim NIP (10 cyfr,
    # `faktury_wymagajace_sprawdzenia`), więc dostawca ma NIP. Numer nie jest numerem KSeF.
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            zrodlo, kraj_dostawcy, dostawca_nr_vat, netto_pln
        ) VALUES (?, ?, '5252248481', 'Dostawca Alfa Sp. z o.o.', '1122003017',
                  '2026-12-01', '2026-12-01', '2026-12-01', '2026-12-01', ?, '0.00', ?,
                  'PLN', '', 'poza_ksef', 'PL', NULL, ?)
        """,
        (f"POZA-KSEF/IE1234567FA/{numer}", numer, brutto, brutto, brutto),
    )
    conn.commit()


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


def test_zaplata_gotowka_na_pelna_kwote_zostaje_do_cofniecia(conn, cfg):
    # Faktura 2 000 zł, poniżej progu, zapłacona gotówką w całości: wypada z „Do zapłaty”, ale zapis zostaje
    # na liście do cofnięcia, żeby pomyłkę dało się cofnąć w oknie i na stronie.
    _faktura_zakupu(conn, nr="KSEF-GOTOWKA", netto="2000.00", data_wystawienia="2026-12-01")
    faktura = int(conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = 'KSEF-GOTOWKA'").fetchone()[0])
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 12, 10),
        kwota_tekst="2000,00",
        kontekst=kontekst_testowy("zaplata gotowka pelna"),
    )

    assert uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20)) == ()
    lista = uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn)
    assert [(p.faktura_zakupu_id, p.data_ostatniej, p.kwota_ostatniej) for p in lista] == [
        (faktura, date(2026, 12, 10), Decimal("2000.00"))
    ]

    uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
        cfg,
        conn,
        faktura_zakupu_id=faktura,
        wpis_id=lista[0].wpis_id,
        powod="pomyłka",
        kontekst=kontekst_testowy("cofnij zaplate"),
    )
    assert uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn) == ()


def test_faktury_spoza_ksef_nie_niosa_sztucznego_numeru_ani_tytulu_zbiorczego(conn):
    # Dwie faktury spoza KSeF od jednego dostawcy, każda powyżej progu. Numer POZA-KSEF nie jest
    # numerem KSeF: nie trafia do tytułu przelewu ani do przelewu zbiorczego (art. 108g ustawy o VAT).
    _faktura_spoza_ksef(conn, numer="FV 1", brutto="20000.00")
    _faktura_spoza_ksef(conn, numer="FV 2", brutto="20000.00")

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert len(pozycje) == 2
    for pozycja in pozycje:
        assert pozycja.faktura.nr_ksef is None
        assert pozycja.tytul_przelewu is None
        assert pozycja.przelew_zbiorczy is None


def test_faktura_bez_nip_nie_ma_obowiazku_sprawdzenia_rachunku(conn):
    # Import usług bez NIP sprzedawcy: 20 000 zł jest powyżej progu, ale rachunku nie ma czego sprawdzić w wykazie MF.
    # Lista zostaje bez obowiązku sprawdzenia, a oznaczenie mówi, dlaczego.
    _faktura_spoza_ksef(conn, numer="FV OBOWIAZEK", brutto="20000.00")
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_nip = NULL WHERE numer_faktury = 'FV OBOWIAZEK'")
    conn.commit()

    assert uslugi_kontrahenci.faktury_do_sprawdzenia_rachunku(conn) == []
    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))
    assert len(pozycje) == 1
    assert pozycje[0].powyzej_progu is False
    assert pozycje[0].oznaczenie_sprawdzenia.startswith("Bez NIP sprzedawcy")


def test_faktura_bez_nip_odmawia_sprawdzenia_rachunku_i_zaw_nr(conn):
    # Bez NIP sprzedawcy nie ma z czym porównać rachunku: sprawdzenie i ZAW-NR odmawiają wyjątkiem, a nie `TypeError`.
    _faktura_spoza_ksef(conn, numer="FV ODMOWA", brutto="20000.00")
    faktura = int(conn.execute("SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FV ODMOWA'").fetchone()[0])
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_nip = NULL WHERE id = ?", (faktura,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci._sprawdz_nip_sprzedawcy(conn, "1111111111", faktura)
    assert blad.value.kod == "rachunek.brak_nip"

    with pytest.raises(NieprawidloweDaneError):
        uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
            conn,
            nip=None,
            rachunek="PL 10 2030 4050 6070 8090 1011 1213",
            data_zlozenia=date(2026, 12, 20),
            kontekst=kontekst_testowy("zaw-nr bez nip"),
        )


def test_data_zaplaty_na_fakturze_bez_nip_znaczy_zaplate(conn):
    # Faktura z datą zapłaty jest zapłacona. Bez NIP nie ma skutku w kosztach ani ZAW-NR, więc wypada z listy,
    # tak samo poniżej i powyżej progu: nie ma przelewu do zrobienia i nie ma czego orzekać.
    _faktura_spoza_ksef(conn, numer="FV ZAPL-MALA", brutto="2000.00")
    _faktura_spoza_ksef(conn, numer="FV ZAPL-DUZA", brutto="20000.00")
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_nip = NULL WHERE numer_faktury LIKE 'FV ZAPL-%'")
    conn.execute("UPDATE faktura_zakupu SET data_zaplaty = '2026-12-01' WHERE numer_faktury LIKE 'FV ZAPL-%'")
    conn.commit()

    assert uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20)) == ()


_RACHUNEK_WYKAZ_N11 = "61109010140000071219812874"
_RACHUNEK_SPOZA_N11 = "10203040506070809010111213"
_RACHUNEK_WLASNY_PLN_N11 = "PL27114020040000300201355387"


def _id_faktury_poza_ksef(conn, numer: str) -> int:
    return int(conn.execute("SELECT id FROM faktura_zakupu WHERE numer_faktury = ?", (numer,)).fetchone()[0])


def test_zaplacona_faktura_z_dawnym_sprawdzeniem_zostaje_gdy_zaplata_poszla_spoza_wykazu(conn):
    """Dwie faktury 20 000 zł od tego samego dostawcy, obie z pozytywnym sprawdzeniem rachunku w wykazie (14.12 i 15.12),
    obie zapłacone z wyciągu 15.12. Pierwsza zapłacona na rachunek spoza wykazu: zapłata ma skutek w kosztach i wymaga
    ZAW-NR, więc faktura zostaje na liście (zapłacona, bez tytułu). Druga zapłacona na rachunek potwierdzony 15.12: schodzi
    z listy. Przed poprawką pierwsza też znikała, bo samo sprawdzenie rachunku faktury zdejmowało ją z listy."""
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nazwa, iban, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', 'Testowa firma', ?, 'PLN', 'recznie', 1, 0)",
        (_RACHUNEK_WLASNY_PLN_N11,),
    )
    _faktura_spoza_ksef(conn, numer="FV N11-SPOZA", brutto="20000.00")
    _faktura_spoza_ksef(conn, numer="FV N11-WYKAZ", brutto="20000.00")
    spoza = _id_faktury_poza_ksef(conn, "FV N11-SPOZA")
    wykaz = _id_faktury_poza_ksef(conn, "FV N11-WYKAZ")
    nip = "5252248481"
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany, "
        "request_id, faktura_zakupu_id) VALUES (?, ?, ?, '2026-12-14', 1, 'MF-TEST-N11-A', ?)",
        (nip, _RACHUNEK_WYKAZ_N11, _RACHUNEK_WYKAZ_N11, spoza),
    )
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany, "
        "request_id, faktura_zakupu_id) VALUES (?, ?, ?, '2026-12-15', 1, 'MF-TEST-N11-B', ?)",
        (nip, _RACHUNEK_WYKAZ_N11, _RACHUNEK_WYKAZ_N11, wykaz),
    )
    for faktura, rachunek, hash_ in ((spoza, _RACHUNEK_SPOZA_N11, "h-n11-a"), (wykaz, _RACHUNEK_WYKAZ_N11, "h-n11-b")):
        conn.execute(
            "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
            "hash_pozycji, kontrahent_rachunek, faktura_zakupu_id, pewnosc_dopasowania, data_zlecenia) "
            "VALUES (?, '2026-12-15', '-20000.00', 'Zapłata FZ', 'wyciag.csv', 'csv', ?, ?, ?, 'pewne', '2026-12-15')",
            (_RACHUNEK_WLASNY_PLN_N11, hash_, rachunek, faktura),
        )
    conn.commit()

    pozycje = {p.faktura.faktura_zakupu_id: p for p in uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))}

    assert set(pozycje) == {spoza}
    assert pozycje[spoza].zaplacona is True
    assert pozycje[spoza].tytul_przelewu is None


def test_reczna_zaplata_na_metodzie_kasowej_zalicza_fakture_do_zaplaconych(conn):
    # Faktura 2 000 zł, poniżej progu, zapłacona ręcznie na metodzie kasowej nabywcy 10.12: wypada z „Do zapłaty”
    # jak zapłata gotówką, bo druga zapłata tej samej faktury byłaby podwójnym przelewem. Przed poprawką lista
    # dawała do zapłaty pełne 2 000 zł, bo `_zaplacono` tej tabeli nie czytało.
    fz = _faktura_zakupu(conn, nr="KSEF-RECZNA", netto="2000.00", data_wystawienia="2026-12-01")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) VALUES (?, ?, ?)",
        (fz, "2026-12-10", "2000.00"),
    )
    conn.commit()

    assert uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20)) == ()


def test_reczna_zaplata_na_metodzie_kasowej_przy_fakturze_walutowej_jest_nieustalona(conn):
    # Faktura 100 EUR po kursie NBP 4,3100 to 431,00 zł. Ręczna zapłata 431,00 zł jest w złotych, a faktura w euro,
    # więc program nie wie, ile euro zapłacono. Jak przy gotówce: pozycja zostaje na liście bez tytułu, z komunikatem.
    fz = _faktura_zakupu(
        conn, nr="EUR-RECZNA", waluta="EUR", netto="100.00", netto_pln="431.00", kurs_nbp="4,3100",
        tabela_nbp="170/A/NBP/2026", data_wystawienia="2026-12-01",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) VALUES (?, ?, ?)",
        (fz, "2026-12-10", "431.00"),
    )
    conn.commit()

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert [p.faktura.nr_ksef for p in pozycje] == ["EUR-RECZNA"]
    assert pozycje[0].zaplacona is False
    assert pozycje[0].nieustalona is not None
    assert pozycje[0].tytul_przelewu is None


def test_data_zaplaty_z_przyszlosci_nie_oznacza_zaplaty(conn):
    # Dwie faktury 2 000 zł, poniżej progu. Pierwsza ma datę zapłaty 10.01.2027, czyli po dniu płatności 20.12.2026:
    # na ten dzień nie jest zapłacona, więc zostaje na liście z tytułem. Druga ma datę 20.12.2026, czyli dzień płatności:
    # jest zapłacona i wypada. Przed poprawką obie wypadały, bo sama data zapłaty je zamykała.
    przyszla = _faktura_zakupu(conn, nr="KSEF-PRZYSZLA", netto="2000.00", data_wystawienia="2026-12-01")
    dzis = _faktura_zakupu(conn, nr="KSEF-DZIS", netto="2000.00", data_wystawienia="2026-12-01")
    conn.execute("UPDATE faktura_zakupu SET data_zaplaty = ? WHERE id = ?", ("2027-01-10", przyszla))
    conn.execute("UPDATE faktura_zakupu SET data_zaplaty = ? WHERE id = ?", ("2026-12-20", dzis))
    conn.commit()

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert [p.faktura.nr_ksef for p in pozycje] == ["KSEF-PRZYSZLA"]
    assert pozycje[0].zaplacona is False
    assert "KSEF-PRZYSZLA" in pozycje[0].tytul_przelewu


def _zapytania(conn, funkcja):
    """Wynik `funkcja()` i liczba zapytań SQL, jakie wykonała (śledzenie połączenia)."""
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        wynik = funkcja()
    finally:
        conn.set_trace_callback(None)
    return wynik, len(zapytania)


def _xml_korekty_wskazuje(tmp_path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """XML korekty KOR z `DaneFaKorygowanej`: program czyta z niego numer KSeF faktury, którą korekta koryguje."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NS_MAIN}"><Fa>'
        "<RodzajFaktury>KOR</RodzajFaktury>"
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "</Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def test_cofniecie_gotowki_z_zamknietego_miesiaca_odmawia_i_zostawia_wiersz(conn, cfg):
    # Gotówka z 10.05.2027 za fakturę, maj zamknięty: cofnięcie gotówki zmieniłoby zamknięte księgi. Odmowa z
    # kodem zamkniętego miesiąca i wiersz zostaje. Przed poprawką cofnięcie przechodziło bez sprawdzenia.
    _faktura_zakupu(conn, nr="KSEF-GOTOWKA-MAJ", netto="2000.00", data_wystawienia="2027-05-02")
    faktura = int(conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = 'KSEF-GOTOWKA-MAJ'").fetchone()[0])
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2027, 5, 10),
        kwota_tekst="2000,00",
        kontekst=kontekst_testowy("zaplata gotowka maj"),
        dzisiaj=date(2027, 6, 1),
    )
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2027-05')")
    conn.commit()
    (wpis,) = uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.cofnij_zaplate_bez_rachunku(
            cfg,
            conn,
            faktura_zakupu_id=faktura,
            wpis_id=wpis.wpis_id,
            powod="pomyłka",
            kontekst=kontekst_testowy("cofnij gotowke maj"),
        )

    assert blad.value.kod == "podatki.vat_kasowy_miesiac_zamkniety"
    assert len(uslugi_kontrahenci.faktury_z_zaplata_bez_rachunku(conn)) == 1


def test_korekta_bez_zaplaty_schodzi_do_naleznosci_i_nadplata_odmawia(conn, tmp_path):
    # Faktura 1230 zł i jej korekta -615 zł (XML wskazuje numer KSeF faktury), korekta bez własnej zapłaty. Na liście
    # jedna pozycja z należnością 615 zł, a korekta nie jest osobną pozycją. Gotówka 700 zł przekracza należność,
    # więc odmowa z kodem nadpłaty. Przed poprawką były dwie pozycje (1230 zł i korekta) i gotówka 700 zł przechodziła.
    pierwotna = _faktura_zakupu(conn, nr="KSEF-PIERWOTNA", netto="1230.00", data_wystawienia="2026-12-01")
    korekta = _faktura_zakupu(conn, nr="KSEF-KOREKTA", netto="-615.00", data_wystawienia="2026-12-05")
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (_xml_korekty_wskazuje(tmp_path, "korekta.xml", "KSEF-PIERWOTNA"), korekta),
    )
    conn.commit()

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))

    assert [p.faktura.faktura_zakupu_id for p in pozycje] == [pierwotna]
    assert pozycje[0].faktura.brutto == Decimal("615.00")
    # Komunikat MPP z faktury pierwotnej (1230 zł) nie wychodzi: podaje kwotę po korektach.
    assert pozycje[0].komunikat_mpp is not None
    assert "615,00" in pozycje[0].komunikat_mpp
    assert "komunikat MPP (art. 108a" not in pozycje[0].komunikat_mpp

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn,
            faktura_zakupu_id=pierwotna,
            data=date(2026, 12, 10),
            kwota_tekst="700,00",
            kontekst=kontekst_testowy("gotowka 700"),
        )
    assert blad.value.kod == "zaplata.nadplata"


def test_lista_do_zaplaty_nie_pyta_bazy_za_kazda_dawno_zaplacona_fakture(conn):
    # 10 i 200 faktur po 100 zł, każda zapłacona przed dniem płatności, poniżej progu: lista jest pusta, a liczba
    # zapytań nie rośnie z liczbą faktur. Przed poprawką rosła około 3 na fakturę.
    def _dodaj(od: int, do: int) -> int:
        for i in range(od, do):
            _faktura_zakupu(conn, nr=f"KSEF-STARA-{i}", netto="100.00", data_wystawienia="2026-12-01")
            conn.execute("UPDATE faktura_zakupu SET data_zaplaty = '2026-12-10' WHERE nr_ksef = ?", (f"KSEF-STARA-{i}",))
        conn.commit()
        return int(conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (f"KSEF-STARA-{do - 1}",)).fetchone()[0])

    ostatnia = _dodaj(0, 10)
    wynik10, zapytan10 = _zapytania(conn, lambda: uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20)))
    _, zapytan_pojedyncza10 = _zapytania(
        conn, lambda: uslugi_kontrahenci.faktura_do_zaplaty(conn, ostatnia, date(2026, 12, 20))
    )
    _dodaj(10, 200)
    wynik200, zapytan200 = _zapytania(conn, lambda: uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20)))
    _, zapytan_pojedyncza200 = _zapytania(
        conn, lambda: uslugi_kontrahenci.faktura_do_zaplaty(conn, ostatnia, date(2026, 12, 20))
    )

    assert wynik10 == () and wynik200 == ()
    assert zapytan200 == zapytan10
    assert zapytan_pojedyncza200 == zapytan_pojedyncza10


def test_faktura_do_zaplaty_sprawdza_jedna_fakture_i_wola_108g_raz(conn, monkeypatch):
    # Pięć niezapłaconych faktur, pojedyncza kontrola trzeciej: jedna pozycja i jedno wywołanie obowiązku art. 108g.
    # Przed poprawką kontrola budowała listę dla wszystkich faktur i pięć wywołań.
    ids = [
        _faktura_zakupu(conn, nr=f"KSEF-NIEZAPL-{i}", netto="2000.00", data_wystawienia="2026-12-01")
        for i in range(5)
    ]
    wywolania: list[object] = []
    prawdziwy = bank_dopasowanie.obowiazek_108g

    def sledzony(*args, **kwargs):
        wywolania.append(kwargs.get("nr_ksef"))
        return prawdziwy(*args, **kwargs)

    monkeypatch.setattr(bank_dopasowanie, "obowiazek_108g", sledzony)

    pozycja = uslugi_kontrahenci.faktura_do_zaplaty(conn, ids[2], date(2026, 12, 20))

    assert pozycja is not None
    assert pozycja.faktura.faktura_zakupu_id == ids[2]
    assert wywolania == ["KSEF-NIEZAPL-2"]


def test_zaplacone_ponizej_progu_daja_jedno_zapytanie_zbiorcze(conn):
    # 20 zapłaconych faktur poniżej progu: lista czyta daty zapłat i ostatnie sprawdzenia po jednym zapytaniu zbiorczym,
    # a nie po jednym na fakturę.
    for i in range(20):
        _faktura_zakupu(conn, nr=f"KSEF-ZAPL-{i}", netto="100.00", data_wystawienia="2026-12-01")
        conn.execute("UPDATE faktura_zakupu SET data_zaplaty = '2026-12-10' WHERE nr_ksef = ?", (f"KSEF-ZAPL-{i}",))
    conn.commit()

    sql: list[str] = []
    conn.set_trace_callback(sql.append)
    try:
        wynik = uslugi_kontrahenci.do_zaplaty(conn, date(2026, 12, 20))
    finally:
        conn.set_trace_callback(None)

    assert wynik == ()
    assert sum("SELECT id, data_zaplaty FROM faktura_zakupu" in s for s in sql) == 1
    assert sum("SELECT faktura_zakupu_id, MAX(data_sprawdzenia) FROM weryfikacja_rachunku" in s for s in sql) == 1
