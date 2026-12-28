"""Metoda kasowa (art. 21 ust. 1 ustawy o VAT) w profilu podatnika VAT czynnego.

Odpowiedź jest potrzebna tylko przy kwartalnym JPK: mały podatnik na metodzie kasowej składa
deklaracje kwartalne (art. 99 ust. 2), więc profil miesięczny jej nie wymaga i nie blokuje
faktury ani JPK_V7M. Dla kwartalnego „tak” odmawia fakturę i JPK z cytatem, a brak odpowiedzi
(wiersz sprzed migracji 0163) też odmawia z poleceniem wpisu. Termin zawiadomienia z art. 99
ust. 3 pkt 1 liczy się z dnia 25. drugiego miesiąca kwartału, z przesunięciem na dzień roboczy.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError, PodatkiError, VatJpkError
from eliczydlo.core import db
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.podatki import profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import skrzynka
from eliczydlo.zlozenia import model as zlozenia_model


def _konfig(forma_prawna: str, rodzaj_ksiegi: str) -> SimpleNamespace:
    return SimpleNamespace(
        data_rozpoczecia=date(2026, 1, 1),
        rodzaj_ksiegi=rodzaj_ksiegi,
        dane_surowe={"firma": {"forma_prawna": forma_prawna}},
    )


KONFIG = _konfig("jdg", "kpir")
KONFIG_SPOLKI = _konfig("sp_zoo", "ksiegi_handlowe")


def _probe(dzien, rodzaj="brak_id", waluta="PLN", stawki=("23",)):
    """Dane faktury, które czyta bramka metody kasowej (bez pełnej faktury)."""
    return SimpleNamespace(
        data_sprzedazy=dzien,
        waluta=waluta,
        korekta=None,
        nabywca=SimpleNamespace(rodzaj_id=rodzaj, nip=""),
        pozycje=tuple(SimpleNamespace(stawka_vat=s) for s in stawki),
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(conn, *, czestotliwosc="miesieczna", metoda=False, od=date(2026, 1, 1), do=None, status="czynny"):
    """Zapis przez walidację profilu. `metoda=None` zostawia NULL tylko dla profilu, który wolno
    zapisać bez odpowiedzi (miesięczny); kwartalny bez odpowiedzi ustawiamy wprost w bazie, jak
    wiersz sprzed migracji 0163, bo walidacja zapisu go nie przepuszcza."""
    pid = profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania="liniowy",
        status_vat=status,
        czestotliwosc_jpk=czestotliwosc,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        metoda_kasowa=metoda,
    )
    return pid


def _wiersz_bez_odpowiedzi(conn, pid):
    conn.execute("UPDATE profil_podatkowy SET metoda_kasowa = NULL WHERE id = ?", (pid,))
    conn.commit()


DNI_CZERWCA = [date(2026, 6, 1), date(2026, 6, 30)]


# --- termin zawiadomienia (art. 99 ust. 3 pkt 1) ---


def test_zawiadomienie_przed_kwartalem_po_zmianie_na_kwartalne_w_2027():
    # Profil kwartalny od 1.10.2027: 25.11.2027 (czwartek). III kwartał 2027: 25.08.2027 (środa),
    # nie 26.07.2027 — dzień 25. liczony od drugiego miesiąca kwartału.
    assert terminarz_model.termin_zawiadomienia_kwartalnego(date(2027, 10, 1)).data == date(2027, 11, 25)
    assert terminarz_model.termin_zawiadomienia_kwartalnego(date(2027, 7, 1)).data == date(2027, 8, 25)


def test_zawiadomienie_z_niedzieli_przesuwa_sie_na_poniedzialek():
    # 25.05.2025 to niedziela: termin ustawowy przesuwa się na 26.05.2025 (art. 12 § 5 OP).
    termin = terminarz_model.termin_zawiadomienia_kwartalnego(date(2025, 4, 1))
    assert termin.data_ustawowa == date(2025, 5, 25)
    assert termin.data == date(2025, 5, 26)


# --- napisy odpowiedzi ---


def test_etykieta_pola_nie_udaje_odpowiedzi_przy_braku():
    assert profil.etykieta_metody_kasowej(None) == "brak odpowiedzi"
    assert profil.etykieta_metody_kasowej(True) == "tak"
    assert profil.etykieta_metody_kasowej(False) == "nie"


def test_tak_cytuje_art_21_i_99_ust_2_i_wymaga_profilu_kwartalnego(conn):
    tekst = profil.komunikat_metody_kasowej(conn, True)
    assert "art. 21 ust. 1" in tekst
    assert "art. 99 ust. 2" in tekst
    assert "Profil miesięczny nie może mieć odpowiedzi" in tekst
    assert "profil kwartalny" in tekst
    assert "3.28" not in tekst


def test_brak_odpowiedzi_podaje_polecenie_wpisu(conn):
    assert "podatki profil ustaw-metode-kasowa" in profil.komunikat_metody_kasowej(conn, None)


def test_nie_nie_blokuje(conn):
    assert profil.komunikat_metody_kasowej(conn, False) is None


# --- stan z dni okresu: profil kwartalny ---


def test_kwartalny_bez_odpowiedzi_daje_none(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False)
    _wiersz_bez_odpowiedzi(conn, pid)
    assert profil.metoda_kasowa_w_dniach(conn, DNI_CZERWCA) is None


def test_kwartalny_tak_daje_true(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    assert profil.metoda_kasowa_w_dniach(conn, DNI_CZERWCA) is True


def test_kwartalny_nie_daje_false(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=False)
    assert profil.metoda_kasowa_w_dniach(conn, DNI_CZERWCA) is False


# --- stan z dni okresu: profil miesięczny i reszta ---


def test_miesieczny_bez_odpowiedzi_nie_blokuje(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    _wiersz_bez_odpowiedzi(conn, pid)
    assert profil.metoda_kasowa_w_dniach(conn, DNI_CZERWCA) is False


def test_miesieczny_tak_jest_sprzeczny_i_blokuje(conn):
    # Mały podatnik na metodzie kasowej składa kwartalne deklaracje (art. 99 ust. 2).
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    conn.execute("UPDATE profil_podatkowy SET metoda_kasowa = 1 WHERE id = ?", (pid,))
    conn.commit()
    assert profil.metoda_kasowa_w_dniach(conn, DNI_CZERWCA) is True


def test_zwolniony_nie_potrzebuje_odpowiedzi(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False, status="zwolniony")
    _wiersz_bez_odpowiedzi(conn, pid)
    assert profil.metoda_kasowa_w_dniach(conn, DNI_CZERWCA) is False


def test_dzien_bez_profilu_nie_blokuje_metoda_tylko_rozstrzyga_status(conn):
    # Brak jakiegokolwiek profilu: pola do odpowiedzi nie ma, a status VAT dnia rozstrzyga config.toml.
    assert profil.metoda_kasowa_w_dniach(conn, [date(2026, 6, 1)]) is False


# --- odmowy faktury ---


def test_faktura_przechodzi_przy_kwartalnym_tak_i_dostaje_p16(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    assert faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1))) is True


def test_faktura_odmowana_przy_miesiecznym_profilu_z_tak(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    conn.execute("UPDATE profil_podatkowy SET metoda_kasowa = 1 WHERE id = ?", (pid,))
    conn.commit()
    with pytest.raises(FakturyError, match="art. 99 ust. 2"):
        faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1)))


def test_faktura_odmowana_przy_kwartalnym_bez_odpowiedzi_z_poleceniem(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False)
    _wiersz_bez_odpowiedzi(conn, pid)
    with pytest.raises(FakturyError, match="ustaw-metode-kasowa"):
        faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1)))


def test_faktura_przechodzi_przy_miesiecznym_bez_odpowiedzi(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    _wiersz_bez_odpowiedzi(conn, pid)
    faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1)))


def test_faktura_odmowana_przy_miesiecznym_tak(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    conn.execute("UPDATE profil_podatkowy SET metoda_kasowa = 1 WHERE id = ?", (pid,))
    conn.commit()
    with pytest.raises(FakturyError, match="art. 99 ust. 2"):
        faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1)))


@pytest.mark.parametrize("stawki", [("np I",), ("23", "np II"), ("0 EX",)])
def test_faktura_z_stawka_spoza_metody_kasowej_odmawia_przed_numerem(conn, stawki):
    # Wzór: np I i np II trafiały na K_11/K_12, których metoda kasowa nie rozkłada; zapłaty idzieły mimo to.
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    with pytest.raises(FakturyError) as blad:
        faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1), stawki=stawki))
    assert blad.value.kod == "faktury.metoda_kasowa_stawka"


def test_wdt_na_metodzie_kasowej_idzie_zwykla_droga_bez_odmowy(conn):
    # Art. 21 ust. 6 pkt 2 lit. b ustawy o VAT: WDT nie idzie na metodzie kasowej, więc kasowy profil jej nie
    # blokuje i faktura nie dostaje P_16. Rejestr VAT pyta o to samo (test_rejestr_vat_kasowa_zagranica.py).
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    probe = _probe(date(2026, 6, 1), rodzaj="vat_ue", stawki=("0 WDT",))
    assert faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, probe) is False


@pytest.mark.parametrize("rodzaj", ["vat_ue", "nr_id", "brak_id"])
def test_nabywca_bez_nip_przechodzi_bez_pytania_wykazu(conn, rodzaj):
    # Wykaz zna tylko polskie NIP, więc nabywca z UE, nr_id albo bez identyfikatora nie ma odpowiedzi wykazu
    # do sprawdzenia i przechodzi z P_16 = 1 (art. 21 ust. 1 pkt 2 ustawy o VAT).
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    probe = _probe(date(2026, 6, 1), rodzaj=rodzaj, stawki=("23",))
    assert faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, probe) is True


def test_faktura_z_23_i_zw_na_metodzie_kasowej_przechodzi(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    assert faktury_wystaw._sprawdz_metode_kasowa_faktury(
        conn, _probe(date(2026, 6, 1), stawki=("23", "zw"))
    ) is True


def test_faktura_przechodzi_przy_kwartalnym_nie(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=False)
    faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1)))


# --- odmowy JPK ---


def test_v7k_przechodzi_przy_kwartalnym_tak(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG, "2026-06", "V7K")


def test_v7m_odmawia_przy_kwartalnym_tak_bo_metoda_kasowa_idzie_kwartalnie(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    with pytest.raises(uslugi_jpk.VatJpkError, match="JPK_V7K"):
        uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG, "2026-06", "V7M")


def test_v7k_przy_miesiecznym_profilu_odmawia_cytujac_art_99_ust_3(conn):
    # Profil miesięczny: deklaracje kwartalne nie przysługują bez zawiadomienia (art. 99 ust. 3 ustawy o VAT).
    _profil(conn, czestotliwosc="miesieczna", metoda=None)
    with pytest.raises(uslugi_jpk.VatJpkError, match=r"art\. 99 ust\. 3"):
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, KONFIG, "2026-06")


def test_v7k_odmawia_przy_kwartalnym_bez_odpowiedzi(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False)
    _wiersz_bez_odpowiedzi(conn, pid)
    with pytest.raises(uslugi_jpk.VatJpkError, match="ustaw-metode-kasowa"):
        uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG, "2026-06", "V7K")


def test_v7m_przechodzi_przy_miesiecznym_bez_odpowiedzi(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    _wiersz_bez_odpowiedzi(conn, pid)
    uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG, "2026-06", "V7M")


def test_v7m_odmawia_przy_miesiecznym_tak(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    conn.execute("UPDATE profil_podatkowy SET metoda_kasowa = 1 WHERE id = ?", (pid,))
    conn.commit()
    with pytest.raises(uslugi_jpk.VatJpkError, match="art. 99 ust. 2"):
        uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG, "2026-06", "V7M")


# --- zapis i zmiana profilu: wymagana odpowiedź tylko dla kwartalnego ---


def test_zapis_kwartalnego_bez_odpowiedzi_odmawia(conn):
    with pytest.raises(NieprawidloweDaneError, match="--metoda-kasowa"):
        _profil(conn, czestotliwosc="kwartalna", metoda=None)


def test_zapis_miesiecznego_bez_odpowiedzi_przechodzi(conn):
    _profil(conn, czestotliwosc="miesieczna", metoda=None)


def test_zapis_miesiecznego_tak_odmawia_z_cytatem(conn):
    with pytest.raises(NieprawidloweDaneError, match="art. 99 ust. 2"):
        _profil(conn, czestotliwosc="miesieczna", metoda=True)


def test_zapis_zwolnionego_bez_odpowiedzi_przechodzi(conn):
    _profil(conn, czestotliwosc="kwartalna", metoda=None, status="zwolniony")


# --- wpis odpowiedzi ---


def test_ustaw_metode_zapisuje_odpowiedz_kwartalnego(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False)
    profil.ustaw_metode_kasowa(conn, profil_id=pid, metoda_kasowa=True)
    assert profil.obowiazujacy(conn, date(2026, 6, 1)).metoda_kasowa is True


def test_ustaw_metode_odmawia_dla_miesiecznego_tak(conn):
    pid = _profil(conn, czestotliwosc="miesieczna", metoda=False)
    with pytest.raises(NieprawidloweDaneError, match="art. 99 ust. 2"):
        profil.ustaw_metode_kasowa(conn, profil_id=pid, metoda_kasowa=True)


def test_ustaw_metode_odmawia_dla_zwolnionego(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False, status="zwolniony")
    with pytest.raises(NieprawidloweDaneError, match="czynnego podatnika VAT"):
        profil.ustaw_metode_kasowa(conn, profil_id=pid, metoda_kasowa=True)


def test_ustaw_metode_odmawia_dla_nieistniejacego_profilu(conn):
    with pytest.raises(NieprawidloweDaneError, match="Nie ma profilu"):
        profil.ustaw_metode_kasowa(conn, profil_id=999, metoda_kasowa=False)


def test_ustaw_metode_po_zlozonym_jpk_v7k_odmawia_i_zostawia_nie(conn):
    """Profil kwartalny od 2026-01-01 z metodą „nie”, za Q1 2026 złożono JPK_V7K (okres 2026-03).
    Zmiana na „tak” dotyczy już złożonego pliku, więc ma odmówić kodem podatki.profil.okres_zlozony
    i zostawić metodę bez zmian (wycofanie zmiany razem z transakcją). Bez tej odmowy UPDATE przechodzi."""
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2026-04-25", status="przyjete", okres="2026-03"
    )
    with pytest.raises(PodatkiError) as blad:
        profil.ustaw_metode_kasowa(conn, profil_id=pid, metoda_kasowa=True)
    assert blad.value.kod == "podatki.profil.okres_zlozony"
    assert profil.obowiazujacy(conn, date(2026, 6, 1)).metoda_kasowa is False


# --- termin w terminarzu ---


def test_terminarz_pokazuje_zawiadomienie_dla_kwartalnego_bez_kasowej(conn):
    pid = _profil(conn, czestotliwosc="kwartalna", metoda=False, od=date(2027, 10, 1))
    terminy = skrzynka._terminy_zawiadomienia_kwartalnego(conn, date(2027, 1, 1))
    assert [t.data for t in terminy] == [date(2027, 11, 25)]

    profil.ustaw_metode_kasowa(conn, profil_id=pid, metoda_kasowa=True)
    assert skrzynka._terminy_zawiadomienia_kwartalnego(conn, date(2027, 1, 1)) == []


def test_zmiana_adresu_w_tym_samym_kwartalnym_rezimie_nie_rodzi_drugiego_zawiadomienia(conn):
    """Kwartalny profil bez kasowej od 1.01.2027, potem zmiana adresu urzędu od 1.07.2027 w tym samym rejimie.
    Zawiadomienie idzie za wejście w rejim: 25.02.2027 (drugi miesiąc I kwartału 2027, czwartek). Przed poprawką
    pętla emitowała drugi termin za 1.07.2027, czyli 25.08.2027.

    MUTACJA-DOWOD: usunięcie warunku na poprzedni profil w `_terminy_zawiadomienia_kwartalnego` daje dwa terminy."""
    _profil(conn, czestotliwosc="kwartalna", metoda=False, od=date(2027, 1, 1), do=date(2027, 6, 30))
    _profil(conn, czestotliwosc="kwartalna", metoda=False, od=date(2027, 7, 1))
    terminy = skrzynka._terminy_zawiadomienia_kwartalnego(conn, date(2027, 1, 1))
    assert [t.data for t in terminy] == [date(2027, 2, 25)]


def test_pierwsze_wejscie_w_kwartalne_z_miesiecznego_rodzi_zawiadomienie(conn):
    """Miesięczny profil do 31.03.2027, kwartalny bez kasowej od 1.04.2027: zawiadomienie za II kwartał 2027
    wypada 25.05.2027 (wtorek, drugi miesiąc kwartału to maj). Zmiana rejimu musi dalej rodzić termin."""
    _profil(conn, czestotliwosc="miesieczna", metoda=False, od=date(2027, 1, 1), do=date(2027, 3, 31))
    _profil(conn, czestotliwosc="kwartalna", metoda=False, od=date(2027, 4, 1))
    terminy = skrzynka._terminy_zawiadomienia_kwartalnego(conn, date(2027, 1, 1))
    assert [t.data for t in terminy] == [date(2027, 5, 25)]


def test_wystawienie_kasowe_odmawia_gdy_wykaz_nie_pytal_o_dzien_dostawy(conn):
    """Nabywca NIP 1234563218 był w wykazie 10.01.2026 jako czynny. Na dzień dostawy 1.06.2026 nikt nie pytał wykazu,
    więc stary wpis w `kontrahenci_cache` nie jest dowodem (art. 21 ust. 1 pkt 1 i 2 ustawy o VAT): odmowa przed numerem.
    Odpowiedź wykazu z dnia dostawy odblokowuje wystawienie."""
    nip = "1234563218"
    _profil(conn, czestotliwosc="kwartalna", metoda=True)
    kontrahenci_cache.zapisz(
        conn, nip=nip, adres="ul. Testowa 1, 00-001 Warszawa", na_dzien=date(2026, 1, 10), status_vat="Czynny"
    )
    probe = _probe(date(2026, 6, 1))
    probe.nabywca = SimpleNamespace(rodzaj_id="nip", nip=nip)
    with pytest.raises(FakturyError) as blad:
        faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, probe)
    assert blad.value.kod == "faktury.metoda_kasowa_nabywca"

    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=nip, dzien=date(2026, 6, 1), status_vat="Czynny", request_id="REQ-TEST"
    )
    assert faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, probe) is True


# --- kartoteka spółki bez odpowiedzi: komunikat wskazuje `vat-spolki popraw` i ekran „VAT i JPK”, nie profil ---


def _spolka_bez_odpowiedzi(conn) -> None:
    """Wiersz kartoteki spółki sprzed migracji 0480: czynny od 1.01.2026, częstotliwość JPK i metoda kasowa puste."""
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2026, 1, 1), status_vat="czynny", podstawa="zgłoszenie VAT-R"
    )


def test_spolka_bez_odpowiedzi_odmawia_jpk_i_wskazuje_kartoteke_spolki(conn):
    _spolka_bez_odpowiedzi(conn)

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG_SPOLKI, "2026-06", "V7M")

    assert "Nie wiadomo, czy spółka rozlicza VAT metodą kasową" in str(blad.value)
    assert "vat-spolki popraw --od 2026-01-01" in str(blad.value)
    assert "VAT i JPK" in str(blad.value)
    assert "Profile podatkowe" not in str(blad.value)
    assert "podatki profil" not in str(blad.value)


def test_spolka_bez_odpowiedzi_nie_wystawia_faktury_i_wskazuje_kartoteke_spolki(conn):
    _spolka_bez_odpowiedzi(conn)

    with pytest.raises(FakturyError) as blad:
        faktury_wystaw._sprawdz_metode_kasowa_faktury(conn, _probe(date(2026, 6, 1)))

    assert blad.value.kod == "faktury.metoda_kasowa"
    assert "vat-spolki popraw" in str(blad.value)
    assert "Profile podatkowe" not in str(blad.value)


def test_co_uzupelnic_spolki_wskazuje_ustal_albo_popraw_a_jdg_zostaje_przy_profilu(conn):
    # Pusta kartoteka: pierwszy wpis przez `ustal`. Wpis bez odpowiedzi: uzupełnienie przez `popraw`.
    tekst_pustej = uslugi_jpk._co_uzupelnic(conn, KONFIG_SPOLKI, "JPK_V7K", "2026-06", kwartalna=True)
    _spolka_bez_odpowiedzi(conn)
    tekst_spolki = uslugi_jpk._co_uzupelnic(conn, KONFIG_SPOLKI, "JPK_V7K", "2026-06", kwartalna=True)
    tekst_jdg = uslugi_jpk._co_uzupelnic(conn, KONFIG, "JPK_V7K", "2026-06", kwartalna=True)

    assert "`vat-spolki ustal " in tekst_pustej and "vat-spolki popraw" not in tekst_pustej
    assert "`vat-spolki popraw " in tekst_spolki and "vat-spolki ustal" not in tekst_spolki
    assert "VAT i JPK" in tekst_pustej and "Profile podatkowe" not in tekst_pustej
    assert "VAT i JPK" in tekst_spolki and "Profile podatkowe" not in tekst_spolki
    assert tekst_jdg == (
        "CO UZUPEŁNIĆ: ekran kartoteki „Profile podatkowe” — dodaj wpis czynnego podatnika VAT "
        "z częstotliwością JPK „kwartalna”, obejmujący ten okres, po czym wygeneruj JPK_V7K ponownie.\n"
    )


def test_spolka_czynna_od_15_dnia_miesiaca_przechodzi_kontrole_metody_kasowej(conn):
    """Kartoteka: zwolniony do 14.06.2026, od 15.06.2026 czynny, kwartalna, metoda kasowa tak. Pierwszy dzień czerwca
    (1.06) trafia w wiersz zwolniony z pustą częstotliwością, który nie rozstrzyga metody. Kontrola idzie od
    pierwszego dnia CZYNNEGO (15.06), więc JPK_V7K za czerwiec przechodzi bez odmowy (`dni` okresu: 1.06 i 30.06)."""
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2026, 1, 1), status_vat="zwolniony", podstawa="zwolnienie z art. 113"
    )
    podatki_status_vat.ustal_spolki(
        conn,
        obowiazuje_od=date(2026, 6, 15),
        status_vat="czynny",
        podstawa="VAT-R",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=True,
    )

    uslugi_jpk._wymagaj_metody_kasowej_jpk(conn, KONFIG, "2026-06", "V7K")
