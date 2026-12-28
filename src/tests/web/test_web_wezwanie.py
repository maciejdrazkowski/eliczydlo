"""Wezwanie do zapłaty na stronie faktur sprzedaży: propozycja (GET)
niczego nie zapisuje, wystawienie (POST) woła TEN SAM adapter co okno
(`klienci.polecenia.wystaw_wezwanie_do_zaplaty`) i zostawia dwa dowody:
plik PDF w `20_BIEZACE/2026/wezwania/` oraz wpis `wezwanie_wystawiono`
w dzienniku zdarzeń. Odmowa domeny (faktura przed terminem) to 400 bez
pliku i bez wpisu. Kurs rekompensaty przychodzi z formularza jako
zatwierdzony; trasa niczego nie pobiera z sieci."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from eliczydlo.faktury import numeracja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.faktury.odtworz import buduj_fa3
from eliczydlo.podatki import rejestr_regul
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.web.dane_faktur import TOKEN
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import liczba_dziennika

NA_DZIEN = "2026-07-19"
TERMIN = date(2026, 6, 29)
_SPRZEDAWCA = Podmiot(
    nip=NIP_TESTOWY,
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)


def _zasiej_nieoplacona(ustawienia, baza, tmp_path, *, numer: str | None = None) -> int:
    """Faktura przyjęta, po terminie (termin 29.06.2026), bez wpłaty —
    dokładnie taki zasiew, jaki zostawia `faktury.wystaw`."""
    if numer is None:
        szkic = numeracja.zarezerwuj_numer(baza, 2026)
        numer = szkic.numer
        faktura_id = szkic.id
    else:
        raise AssertionError("test zasiewu używa rezerwacji numeru")
    dane = DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 6, 10),
        data_sprzedazy=date(2026, 6, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
        termin_platnosci=TERMIN,
    )
    sciezka_xml = tmp_path / f"{numer.replace('/', '_')}.xml"
    sciezka_xml.write_bytes(buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 25, 12, 0, 0)))
    baza.execute(
        """
        UPDATE faktura_sprzedazy SET
            data_wystawienia = '2026-06-10', nabywca_nip = ?, nabywca_nazwa = ?,
            nabywca_adres = ?, tryb_vat = 'zwolniony_113', netto = '1000.00',
            vat = '0.00', brutto = '1000.00', status = 'przyjeta',
            nr_ksef = 'KSEF-WEZWANIE-1', sciezka_xml = ?,
            rachunek_bankowy_iban = 'PL61109010140000071219812874'
        WHERE id = ?
        """,
        (
            _NABYWCA.nip, _NABYWCA.nazwa, "ul. Urzędowa 5, 00-002 Testowo",
            str(sciezka_xml), faktura_id,
        ),
    )
    baza.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
        ) VALUES (?, 1, 'Usługa', '1', 'szt', '1000.00', '1000.00', 'zw',
                  '0.00', '1000.00', 0)
        """,
        (faktura_id,),
    )
    baza.commit()
    return int(faktura_id)


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


@pokrywa_mutacje("wystaw_wezwanie_do_zaplaty")
def test_wystawienie_zapisuje_pdf_i_wpis_dziennika_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    przed = liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono")

    odp = _post(
        klient,
        csrf_sesji,
        f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw",
        zalozenia="tak",
        na_dzien=NA_DZIEN,
        rekompensata="tak",
        kurs="4,2322",
        tabela="103/A/NBP/2026",
        data_kursu="2026-05-29",
        termin_dni="7",
    )

    assert odp.status_code == 200
    assert "Zapisano" in odp.text
    # Trasa nie podaje dnia wystawienia: dokument nosi dzień, w którym wystawiono
    # (dziś), a dzień naliczenia odsetek (NA_DZIEN) jest tylko w treści.
    cel = (
        ustawienia.cfg.sciezka("biezace")
        / "2026"
        / "wezwania"
        / f"FV_2026_1-wezwanie-{date.today().isoformat()}.pdf"
    )
    assert cel.is_file()
    assert cel.read_bytes().startswith(b"%PDF-")
    assert liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono") == przed + 1
    wpis = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    dane = json.loads(wpis)
    # Liczone ręcznie: 1000 zł x 14 % x 1 dzień / 365 = 0,38 zł (30.06) i 1000 zł x 13,75 % x 19 dni / 365 = 7,16 zł
    # (01.07-19.07), razem 7,54 zł. Rekompensata: 40 euro x 4,2322 = 169,288 zł, co do grosza 169,29 zł.
    assert dane["zaleglosc"] == "1000.00"
    assert dane["odsetki"] == "7.54"
    assert dane["od_do"] == "2026-06-30..2026-07-19"
    assert dane["rekompensata"] == "169.29"
    assert dane["kurs"] == "4.2322"
    assert dane["kurs_tabela"] == "103/A/NBP/2026"
    assert dane["kurs_dzien"] == "2026-05-29"

    # Powtórka tego samego tokena NIE wystawia drugiego dokumentu.
    powtorka = _post(
        klient,
        csrf_sesji,
        f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw",
        zalozenia="tak",
        na_dzien=NA_DZIEN,
        rekompensata="tak",
        kurs="4,2322",
        tabela="103/A/NBP/2026",
        data_kursu="2026-05-29",
        termin_dni="7",
    )
    assert "wcześniej" in powtorka.text or "powtórka" in powtorka.text.lower() or "To wynik" in powtorka.text
    assert liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono") == przed + 1


def test_propozycja_pokazuje_odsetki_okresami_i_dzien_kursu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)

    odp = klient.get(f"/faktury-sprzedaz/{faktura_id}/wezwanie?na_dzien={NA_DZIEN}")

    assert odp.status_code == 200
    # 1000 zł * 13,75% * 19 dni / 365 = 7,16 zł; okresy rozdzielone stawkami
    # obwieszczeń (dzień wymagalności 30.06: 14%, od 01.07: 13,75%).
    assert "13,75%" in odp.text
    assert "14,00%" in odp.text
    assert "7,54 zł" in odp.text
    assert "40 euro" in odp.text
    assert "2026-06-01" in odp.text
    assert "2026-05-29" in odp.text
    assert 'action="/faktury-sprzedaz/' + str(faktura_id) + '/wezwanie/wystaw"' in odp.text


def test_odmowa_przed_terminem_to_400_bez_pliku_i_bez_dziennika(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    przed = liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono")

    odp = _post(
        klient,
        csrf_sesji,
        f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw",
        zalozenia="tak",
        na_dzien="2026-06-29",
    )

    assert odp.status_code == 400
    assert "nie jest jeszcze po terminie" in odp.text
    assert not (
        ustawienia.cfg.sciezka("biezace") / "2026" / "wezwania"
    ).exists() or not any((ustawienia.cfg.sciezka("biezace") / "2026" / "wezwania").iterdir())
    assert liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono") == przed


def test_rekompensata_bez_zatwierdzonego_kursu_to_400(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)

    odp = _post(
        klient,
        csrf_sesji,
        f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw",
        zalozenia="tak",
        na_dzien=NA_DZIEN,
        rekompensata="tak",
    )

    assert odp.status_code == 400
    assert "kursu" in odp.text


@pokrywa_mutacje("wystaw_wezwanie_do_zaplaty")
def test_wystawienie_bez_potwierdzenia_zalozen_to_400_bez_pliku_i_dziennika(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    przed = liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono")

    # Pole `zalozenia` nie przychodzi z formularza: trasa podaje `zalozenia_potwierdzone=False`.
    odp = _post(
        klient,
        csrf_sesji,
        f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw",
        na_dzien=NA_DZIEN,
        termin_dni="7",
    )

    assert odp.status_code == 400
    assert "potwierdzenia założeń" in odp.text
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "wezwania"
    assert not katalog.exists() or not any(katalog.iterdir())
    assert liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono") == przed


def test_przycisk_wezwania_jest_na_szczegolach_faktury(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)

    odp = klient.get(f"/faktury-sprzedaz/{faktura_id}")

    assert odp.status_code == 200
    assert f"/faktury-sprzedaz/{faktura_id}/wezwanie" in odp.text
    assert "Wezwanie do zapłaty" in odp.text


def test_brak_stawki_na_dzien_to_odmowa_na_stronie_a_nie_500(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path, monkeypatch: pytest.MonkeyPatch
):
    """Okno odsetek bez obwieszczenia kończy się `PodatkiError` z rejestru.
    Strona ma pokazać ją jak każdą inną odmowę domeny: 200 z komunikatem.
    Przed poprawką wyjątek przechodził przez trasę i kończył się 500."""
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    monkeypatch.setattr(
        rejestr_regul,
        "REGULY",
        tuple(
            r for r in rejestr_regul.REGULY
            if r.klucz != rejestr_regul.ODSETEKI_HANDLOWE_STOPA
        ),
    )

    odp = klient.get(f"/faktury-sprzedaz/{faktura_id}/wezwanie?na_dzien={NA_DZIEN}")

    assert odp.status_code == 200
    assert "Nie ma reguły o kluczu" in odp.text


def test_brak_pliku_xml_to_odmowa_na_stronie_a_nie_500(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    """`odtworz_z_bazy` rzuca zwykły `ValueError`, gdy plik XML faktury
    nie istnieje. Trasa łapie go tak jak POST (`ODMOWY_DOMENOWE`)."""
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?",
        (str(tmp_path / "nie-ma-takiego.xml"), faktura_id),
    )
    baza_ksiegowa.commit()

    odp = klient.get(f"/faktury-sprzedaz/{faktura_id}/wezwanie?na_dzien={NA_DZIEN}")

    assert odp.status_code == 200
    assert "nie istnieje" in odp.text


@pokrywa_mutacje("wystaw_wezwanie_do_zaplaty")
def test_odmowa_wezwania_zwalnia_token_i_poprawione_pola_wykonuja_sie_tym_samym_tokenem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    """Odmowa przed terminem nie zapisuje nic, więc zwalnia token (`odmowa_zwalnia_token`). Poprawiony formularz
    tym samym tokenem wystawia wezwanie. Bez zwolnienia druga próba dostaje zamknięty token i nic nie zapisuje."""
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    przed = liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono")
    sciezka = f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw"

    odmowa = _post(klient, csrf_sesji, sciezka, zalozenia="tak", na_dzien="2026-06-29")
    assert odmowa.status_code == 400
    assert liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono") == przed

    odp = _post(
        klient,
        csrf_sesji,
        sciezka,
        zalozenia="tak",
        na_dzien=NA_DZIEN,
        rekompensata="tak",
        kurs="4,2322",
        tabela="103/A/NBP/2026",
        data_kursu="2026-05-29",
        termin_dni="7",
    )
    assert odp.status_code == 200
    assert "Zapisano" in odp.text
    assert liczba_dziennika(baza_ksiegowa, "wezwanie_wystawiono") == przed + 1


@pokrywa_mutacje("wystaw_wezwanie_do_zaplaty")
def test_drugie_wezwanie_tego_samego_dnia_mowi_o_wczesniejszych_na_stronie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path
):
    """Drugie wezwanie za tę samą fakturę tego samego dnia (inny token) zapisuje się jako `-2.pdf` i mówi
    o wcześniejszym wezwaniu tym samym zdaniem co okno i CLI (`WynikWezwania.zdanie_o_wczesniejszych`).
    Przed poprawką strona pokazuje tylko „Zapisano …”, więc asercja na zdaniu pada."""
    faktura_id = _zasiej_nieoplacona(ustawienia, baza_ksiegowa, tmp_path)
    sciezka = f"/faktury-sprzedaz/{faktura_id}/wezwanie/wystaw"
    pola = {
        "zalozenia": "tak",
        "na_dzien": NA_DZIEN,
        "rekompensata": "tak",
        "kurs": "4,2322",
        "tabela": "103/A/NBP/2026",
        "data_kursu": "2026-05-29",
        "termin_dni": "7",
    }
    pierwsze = _post(klient, csrf_sesji, sciezka, token=TOKEN, **pola)
    assert pierwsze.status_code == 200
    assert "wcześniejsze wezwania" not in pierwsze.text

    drugie = _post(klient, csrf_sesji, sciezka, token=TOKEN + "2", **pola)
    assert drugie.status_code == 200
    assert "-2.pdf" in drugie.text
    assert "Za tę fakturę z tego dnia są już wcześniejsze wezwania (1); ich pliki zostają bez zmian." in drugie.text
