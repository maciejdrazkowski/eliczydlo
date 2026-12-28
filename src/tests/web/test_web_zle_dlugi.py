"""Ulga na złe długi (art. 18f CIT) na stronie: wpis korekty woła tę samą funkcję co CLI.

Odmowa usługi wraca komunikatem na stronie i nie zostawia wiersza w ewidencji różnic ani
wpisu w `zly_dlug_cit`. Ścieżka zapisu (wiersz korekty z kwotą z rozrachunku) ma test
usługi w `test_cit_zle_dlugi.py`; tutaj mierzymy to, co widzi i zapisuje strona.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi.cit import WynikUjecia
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN
from tests.web.test_web_cit import SPOLKA, _okres_i_kartoteka
from tests.web.dane_ekranow import liczba


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_wpis_bez_potwierdzenia_warunkow_nic_nie_zapisuje(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Bez zaznaczenia warunków z art. 18f ust. 9, 10 i 18 strona odmawia, zanim sięgnie do rozrachunku."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "1",
            "potwierdzam": "",
        },
    )
    assert odp.status_code == 409  # odmowa usługi zwraca 409 bez zapisu (`_odpowiedz_zapisu`)
    assert "warunk" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zly_dlug_cit") == 0


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_kwota_kosztowa_z_formularza_idzie_do_uslugi_bez_zmiany(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Pole kosztu przekazuje napis do usługi bez zmian; liczy i odmawia usługa, nie strona."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    wolania: list[dict] = []

    def szpieg(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs)
        raise NieprawidloweDaneError("Podaj kwotę kosztową.", kod="cit.zly_dlug_koszt_nie_podano")

    monkeypatch.setattr(polecenia, "ujmij_zly_dlug", szpieg)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "7",
            "potwierdzam": "tak",
            "koszt": "1000,00",
        },
    )
    assert odp.status_code == 409  # odmowa usługi zwraca 409 bez zapisu (`_odpowiedz_zapisu`)
    assert wolania == [
        {"rozrachunek_id": 7, "potwierdzam_warunki": True, "koszt_tekst": "1000,00", "zlozenie_zeznania": None}
    ]
    assert "Podaj kwotę kosztową." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zly_dlug_cit") == 0


@SPOLKA
def test_odmowa_bez_kosztu_zwalnia_token_do_poprawki(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Odmowa bez kwoty kosztowej nic nie zapisuje, więc zwalnia token: poprawione wysłanie z tym samym
    tokenem wykonuje się, a nie wraca zapisany wynik pierwszej odmowy."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    wolania: list[str] = []

    def szpieg(cfg, conn, *, kontekst, koszt_tekst, **kwargs):
        wolania.append(koszt_tekst)
        if not koszt_tekst.strip():
            raise NieprawidloweDaneError("Podaj kwotę kosztową.", kod="cit.zly_dlug_koszt_nie_podano")
        return WynikUjecia(roznica_id=1, pominiete_okresy=())

    monkeypatch.setattr(polecenia, "ujmij_zly_dlug", szpieg)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "rozrachunek": "7", "potwierdzam": "tak"}
    odp_pierwsza = klient.post("/cit/zle-dlugi/ujmij", data={**dane, "koszt": ""})
    assert "Podaj kwotę kosztową." in odp_pierwsza.text

    odp_druga = klient.post("/cit/zle-dlugi/ujmij", data={**dane, "koszt": "1000,00"})
    assert wolania == ["", "1000,00"]
    assert "Ujęto korektę z art. 18f CIT (różnica nr 1)." in odp_druga.text


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_wpis_nieistniejacego_rozrachunku_odmawia_bez_zapisu(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Rozrachunek, którego nie ma w księgach: odmowa na stronie, zero wierszy korekty."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "999",
            "potwierdzam": "tak",
        },
    )
    assert odp.status_code == 409  # odmowa usługi zwraca 409 bez zapisu (`_odpowiedz_zapisu`)
    assert "Nie ma rozrachunku o identyfikatorze 999" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj IN ('nkup', 'przychod_niepodatkowy')") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zly_dlug_cit") == 0


class _DzisiajLipiec2026(date):
    """`date.today` polecenia: 1.07.2026, po 90. dniu od terminu 31.03.2026 (czyli 29.06.2026), w okresie 2026."""

    @classmethod
    def today(cls) -> date:
        return date(2026, 7, 1)


def _xml_zakupu_od_dostawcy(tmp_path: Path) -> Path:
    """Prawdziwy plik FA(3) zakupu: netto 1000,00 zł, VAT 23 %, P_16 = 2 (dostawca nie rozlicza się metodą kasową).
    Zasilanie czyta P_16 z tego pliku (`rejestr_vat.model`), więc sam wpis w bazie nie wystarcza."""
    dane = DaneFaktury(
        jst=False,
        gv=False,
        numer="FZ R211/2026",
        data_wystawienia=date(2026, 3, 10),
        data_sprzedazy=date(2026, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1111111111", nazwa="Dostawca sp. j.", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa Spółka", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="vat",
        metoda_kasowa=False,
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"
            ),
        ),
    )
    xml = tmp_path / "zakup-R211.xml"
    xml.write_bytes(buduj_fa3(dane))
    return xml


def _zobowiazanie_po_terminie(ustawienia, conn, tmp_path: Path) -> int:
    """Faktura zakupu netto 1000,00 zł i VAT 230,00 zł (brutto 1230,00 zł), wystawiona 10.03.2026 z terminem
    31.03.2026, zadekretowana w spółce, z prawdziwym plikiem XML pod ścieżką w bazie. Zwraca id rozrachunku
    zobowiązania."""
    xml = _xml_zakupu_od_dostawcy(tmp_path)
    xml_bajty = xml.read_bytes()
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            kurs_nbp, tabela_nbp, status_walidacji_xsd
        ) VALUES ('KSEF-R211', 'FZ R211/2026', '1111111111', 'Dostawca sp. j.', ?,
                  ?, ?, ?, ?, '1000.00', '230.00', '1230.00', 'PLN', ?, ?, NULL, NULL, 'ok')
        """,
        (
            NIP_TESTOWY,
            "2026-03-10",
            "2026-03-10",
            "2026-03-10",
            "2026-03-10",
            str(xml),
            hashlib.sha256(xml_bajty).hexdigest(),
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ R211/2026', ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (str(xml), faktura_id),
    )
    conn.commit()
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        ustawienia.cfg,
        conn,
        kontekst=kontekst_testowy("dekret zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=date(2026, 3, 31),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=None,
    )
    assert wynik.rozrachunek_id is not None
    return wynik.rozrachunek_id


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_zobowiazanie_z_kosztem_zapisuje_korekte_przez_prawdziwy_adapter(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch, tmp_path
):
    """Udana droga zapisu na stronie idzie przez prawdziwy adapter `polecenia.ujmij_zly_dlug`, bez szpiega.
    Kwota kosztowa z formularza dochodzi do usługi i zapisuje nkup na 90. dzień oraz wiersz `zly_dlug_cit`.
    Ręcznie: saldo 1230,00 zł × koszt 1000,00 zł / brutto 1230,00 zł = 1000,00 zł = 100000 gr;
    podstawa to saldo 1230,00 zł = 123000 gr; bez rozliczeń granica 0."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    rozrachunek_id = _zobowiazanie_po_terminie(ustawienia, baza_ksiegowa, tmp_path)
    monkeypatch.setattr(polecenia, "date", _DzisiajLipiec2026)

    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": str(rozrachunek_id),
            "potwierdzam": "tak",
            "koszt": "1000,00",
        },
    )
    assert odp.status_code == 200
    roznice = baza_ksiegowa.execute(
        "SELECT id, rodzaj, data_ujecia, kwota_grosze FROM roznica_podatkowa ORDER BY id"
    ).fetchall()
    assert [tuple(w)[1:] for w in roznice] == [("nkup", "2026-06-29", 100000)]
    roznica_id = roznice[0][0]
    assert f"Ujęto korektę z art. 18f CIT (różnica nr {roznica_id})." in odp.text
    zly_dlug = baza_ksiegowa.execute(
        "SELECT rozrachunek_id, etap, roznica_id, data_ujecia, podstawa_grosze, granica_rozliczenia_id "
        "FROM zly_dlug_cit"
    ).fetchall()
    assert [tuple(w) for w in zly_dlug] == [(rozrachunek_id, "dzien_90", roznica_id, "2026-06-29", 123000, 0)]


@SPOLKA
def test_strona_pokazuje_pole_dnia_zlozenia_przy_kandydacie(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Pole dnia złożenia zeznania jest na stronie, obok kosztu, z opisem jak w CLI (`--zlozenie-zeznania`)."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    kandydat = SimpleNamespace(rozrachunek_id=7, kontrahent_nip="1111111111", opis="FZ 1/2026", etap="dzien_90")
    monkeypatch.setattr(polecenia, "pobierz_kandydatow_zlych_dlugow", lambda cfg, conn, **kwargs: [kandydat])
    monkeypatch.setattr(polecenia, "kwota_zlego_dlugu_tekst", lambda k: "1230,00 zł")
    odp = klient.get("/cit")
    assert odp.status_code == 200, odp.text
    assert 'id="zle-dlugi-zlozenie" name="zlozenie"' in odp.text
    assert "Wymagany, gdy wpłata wypada po końcu okresu" in odp.text


@SPOLKA
def test_zla_data_zlozenia_to_odmowa_przed_zapisem_i_token_zostaje_otwarty(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Data złożenia, której nie ma w kalendarzu, to 400 przed wywołaniem usługi. Token nie jest zużyty,
    więc poprawiony formularz z tym samym tokenem wykonuje się."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    wolania: list[object] = []

    def szpieg(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs["zlozenie_zeznania"])
        return WynikUjecia(roznica_id=1, pominiete_okresy=())

    monkeypatch.setattr(polecenia, "ujmij_zly_dlug", szpieg)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "rozrachunek": "7", "potwierdzam": "tak", "koszt": "1000,00"}
    zla = klient.post("/cit/zle-dlugi/ujmij", data={**dane, "zlozenie": "2027-02-31"})
    assert zla.status_code == 400
    assert wolania == []

    dobra = klient.post("/cit/zle-dlugi/ujmij", data={**dane, "zlozenie": "2027-03-15"})
    assert dobra.status_code == 200, dobra.text
    assert wolania == [date(2027, 3, 15)]
    assert "Ujęto korektę z art. 18f CIT (różnica nr 1)." in dobra.text


@SPOLKA
def test_korekta_odwrotna_z_dniem_zlozenia_przekazuje_date_do_uslugi(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Wpłata po końcu okresu (korekta odwrotna) wymaga dnia złożenia zeznania: strona przekazuje go do usługi
    jako datę, a usługa liczy, czy zmniejszenie zostaje w zeznaniu."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    wolania: list[dict] = []

    def szpieg(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs)
        return WynikUjecia(roznica_id=2, pominiete_okresy=())

    monkeypatch.setattr(polecenia, "ujmij_zly_dlug", szpieg)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "7",
            "potwierdzam": "tak",
            "koszt": "",
            "zlozenie": "2027-02-15",
        },
    )
    assert odp.status_code == 200, odp.text
    assert wolania == [
        {"rozrachunek_id": 7, "potwierdzam_warunki": True, "koszt_tekst": "", "zlozenie_zeznania": date(2027, 2, 15)}
    ]
    assert "Ujęto korektę z art. 18f CIT (różnica nr 2)." in odp.text


@SPOLKA
def test_pominiete_zamkniete_okresy_dopisuja_zdanie_na_stronie(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Gdy część wpłat wypada w zamkniętym okresie, strona dopisuje do komunikatu zdanie z nazwą okresu.
    Numer różnicy strona bierze z `roznica_id` wyniku usługi, a nie z samej liczby."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)

    def szpieg(cfg, conn, *, kontekst, **kwargs):
        return WynikUjecia(roznica_id=3, pominiete_okresy=("2027",))

    monkeypatch.setattr(polecenia, "ujmij_zly_dlug", szpieg)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "7",
            "potwierdzam": "tak",
            "koszt": "",
        },
    )
    assert odp.status_code == 200, odp.text
    assert (
        "Ujęto korektę z art. 18f CIT (różnica nr 3). "
        "Wpłaty z okresu „2027” nie weszły do wpisu, bo za lata tych okresów złożono CIT-8. "
        "Ich korekta wymaga korekty złożonego zeznania poza programem." in odp.text
    )
