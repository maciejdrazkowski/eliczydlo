"""Stan formularza, propozycja faktury i lista stałych klientów (F17).

Każda uwaga recenzji ma swój przypadek. Faktury wystawia się przez prawdziwy przepływ formularza
w trybie offline, więc propozycja czyta ich XML, a nie wiersze wpisane ręcznie do bazy.
Sumy liczone ręcznie: netto 3800,00 zł, VAT 23 % 874,00 zł, brutto 4674,00 zł.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import FakturyError
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.klienci import formularze_faktury, polecenia
from eliczydlo.uslugi import formularz_faktury as uslugi_formularz
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import sme as uslugi_sme
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_polecenia_faktura_z_formularza import (  # noqa: F401  (cfg i conn to fixtury)
    NIP_NABYWCY,
    POLA,
    POLA_WDT,
    POZYCJE_WDT,
    _KURSY_WDT,
    _wystaw,
    cfg,
    conn,
)

DZIEN = date(2026, 8, 26)
POLA_VAT = {**POLA, "tryb_vat": "vat"}
POZYCJA_SERWIS = [
    {"nazwa": "Serwis", "ilosc": "1", "jm": "szt", "cena_netto": "3800,00", "stawka_vat": "23", "zalacznik_15": False}
]


def _nip(i: int) -> str:
    """Fikcyjny NIP nabywcy, dziesięć cyfr. Drugi znak to 1, więc przechodzi wzorzec XSD `[1-9]((\\d[1-9])|([1-9]\\d))\\d{7}`."""
    return f"11{i:08d}"


def _fv(cfg, conn, *, nip=NIP_NABYWCY, dzien=date(2026, 8, 25), nazwa="Serwis Testowy",
        pola=None, pozycje=None, termin=None):
    """Wystawia FV w trybie offline z napisów formularza i zwraca wynik wystawienia."""
    pola_fv = {
        **POLA_VAT,
        "data_wystawienia": dzien.isoformat(),
        "data_sprzedazy": dzien.isoformat(),
        "nabywca_nazwa": nazwa,
        **(pola or {}),
    }
    return _wystaw(
        cfg,
        conn,
        kontekst_testowy(f"faktura F17 dla {nazwa}"),
        nabywca_nip=nip,
        pola=pola_fv,
        pozycje=pozycje or POZYCJA_SERWIS,
        termin=termin,
    )


def _stan(cfg, conn, *, pola=POLA_VAT, pozycje=POZYCJA_SERWIS, nip=NIP_NABYWCY):
    return formularze_faktury.stan_formularza(cfg, conn, nabywca_nip=nip, pola=pola, pozycje=pozycje)


def _asdict(propozycja) -> list[dict]:
    return [dataclasses.asdict(p) for p in propozycja.pozycje]


def _liczba(conn, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def _jdg(katalog):
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa Jan Kowalski",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    return wynik.plik_config


# --- propozycja z ostatniej FV (uwagi 1, 2, 6) ------------------------------------------------


def test_propozycja_z_ostatniej_fv_podaje_pozycje_i_termin_a_jst_zostaje_do_potwierdzenia(cfg, conn):
    _fv(cfg, conn, termin=date(2026, 9, 8))

    propozycja = uslugi_formularz.propozycja_dla_nabywcy(conn, NIP_NABYWCY, DZIEN)

    assert propozycja is not None
    assert [(p.nazwa, p.ilosc, p.cena_netto, p.stawka_vat) for p in propozycja.pozycje] == [
        ("Serwis", "1", "3800,00", "23")
    ]
    assert propozycja.dni_terminu == 14
    assert dict(propozycja.do_potwierdzenia)["JST"] == "nie"

    # Formularz nie zaznacza JST z poprzedniej faktury: bez świeżej odpowiedzi zapis odmawia.
    pola_bez_jst = {k: v for k, v in POLA_VAT.items() if k not in ("jst", "gv")}
    pozycje = _asdict(propozycja)
    stan_bez_odpowiedzi = _stan(cfg, conn, pola=pola_bez_jst, pozycje=pozycje)
    assert [pole for pole, _komunikat in stan_bez_odpowiedzi.bledy] == ["znaczniki JST i GV"]
    assert stan_bez_odpowiedzi.sumy is None
    with pytest.raises(formularze_faktury.BladFormularzaFakturyError, match="JST"):
        polecenia.podsumuj_fakture_z_formularza(
            cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=pola_bez_jst, pozycje=pozycje
        )

    # Z odpowiedzią „nie” sumy to 3 800,00 netto, 874,00 VAT i 4 674,00 brutto.
    stan = _stan(cfg, conn, pola=POLA_VAT, pozycje=pozycje)
    assert stan.bledy == ()
    assert stan.sumy == ("3800,00", "874,00", "4674,00")


def test_cena_i_ilosc_z_propozycji_zachowuja_pelna_precyzje(cfg, conn):
    """Uwaga 2: cena 0,1234 i ilość 1,125 nie mogą zostać zaokrąglone ani zapisane z kropką."""
    _fv(
        cfg,
        conn,
        pozycje=[
            {"nazwa": "Gruz", "ilosc": "10000", "jm": "kg", "cena_netto": "0,1234", "stawka_vat": "23", "zalacznik_15": False},
            {"nazwa": "Robocizna", "ilosc": "1,125", "jm": "godz", "cena_netto": "800,00", "stawka_vat": "23", "zalacznik_15": False},
        ],
    )

    propozycja = uslugi_formularz.propozycja_dla_nabywcy(conn, NIP_NABYWCY, DZIEN)

    assert [(p.cena_netto, p.ilosc) for p in propozycja.pozycje] == [
        ("0,1234", "10000"),
        ("800,00", "1,125"),
    ]
    stan = _stan(cfg, conn, pozycje=_asdict(propozycja))
    assert stan.bledy == ()
    assert stan.sumy == ("2134,00", "490,82", "2624,82")


def test_propozycja_niesie_rodzaj_zal15_i_znaczniki_uslugi_do_potwierdzenia(cfg, conn):
    """Uwaga 6: rodzaj towar/usługa z załącznika 15 idzie do pozycji, a trzy znaczniki usług do potwierdzenia."""
    _fv(
        cfg,
        conn,
        pola={"usluga_art19a_5pkt4": True, "okres_od": "2026-08-01", "okres_do": "2026-08-25"},
        pozycje=[
            {"nazwa": "Najem hali", "ilosc": "1", "jm": "mies", "cena_netto": "3800,00", "stawka_vat": "23",
             "zalacznik_15": True, "towar_zal15": "usluga"},
        ],
        termin=date(2026, 9, 8),
    )

    propozycja = uslugi_formularz.propozycja_dla_nabywcy(conn, NIP_NABYWCY, DZIEN)

    assert propozycja.pozycje[0].zalacznik_15 is True
    assert propozycja.pozycje[0].towar_zal15 == "usluga"
    potwierdzenie = dict(propozycja.do_potwierdzenia)
    assert potwierdzenie["art. 19a ust. 5 pkt 4"] == "tak"
    assert potwierdzenie["art. 19a ust. 3 i 4"] == "nie"
    assert potwierdzenie["okresowa"] == "nie"


# --- widoczne pola i termin (uwagi 1, 3) -----------------------------------------------------


def test_termin_w_polu_daje_te_same_sumy_co_podsumowanie_z_terminem(cfg, conn):
    """Uwaga 1: termin z pola formularza nie może być traktowany jak nieznane pole nagłówka."""
    stan = _stan(cfg, conn, pola={**POLA_VAT, "termin_platnosci": "2026-09-08"})
    podsumowanie = polecenia.podsumuj_fakture_z_formularza(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        nabywca_nip=NIP_NABYWCY,
        pola=POLA_VAT,
        pozycje=POZYCJA_SERWIS,
        termin=date(2026, 9, 8),
    )

    assert stan.bledy == ()
    assert stan.sumy == (
        formatuj_kwote(podsumowanie.netto),
        formatuj_kwote(podsumowanie.vat),
        formatuj_kwote(podsumowanie.brutto),
    )


def test_art19a_5pkt4_z_terminem_i_okresem_przechodzi_stan(cfg, conn):
    pola = {
        **POLA_VAT,
        "usluga_art19a_5pkt4": True,
        "termin_platnosci": "2026-09-08",
        "okres_od": "2026-08-01",
        "okres_do": "2026-08-25",
    }

    stan = _stan(cfg, conn, pola=pola)

    assert stan.bledy == ()
    assert stan.sumy == ("3800,00", "874,00", "4674,00")
    assert {"termin_platnosci", "okres_od", "okres_do"} <= set(stan.widoczne)


@pytest.mark.parametrize("znacznik", ["usluga_art19a_5pkt4", "usluga_art19a_ust3_4"])
def test_okres_jest_widoczny_przy_uslugach_art19a(cfg, conn, znacznik):
    """Uwaga 3: okres idzie przy art. 19a ust. 5 pkt 4 i ust. 3 i 4, a termin płatności jest widoczny zawsze."""
    stan = _stan(cfg, conn, pola={**POLA_VAT, znacznik: True})

    assert {"termin_platnosci", "okres_od", "okres_do"} <= set(stan.widoczne)


def test_usluga_okresowa_nie_pokazuje_okresu_a_termin_jest_zawsze(cfg, conn):
    """Uwaga 3: usługa okresowa z art. 14 ust. 1e PIT nie przyjmuje okresu, więc pola okresu są ukryte."""
    stan = _stan(cfg, conn, pola={**POLA_VAT, "usluga_okresowa": True})

    assert "okres_od" not in stan.widoczne
    assert "okres_do" not in stan.widoczne
    assert "termin_platnosci" in stan.widoczne
    assert "termin_platnosci" in _stan(cfg, conn).widoczne


# --- odmowy zamiast wyjątków (uwagi 4, 5) -----------------------------------------------------


def test_pusta_data_sprzedazy_przy_zwyklej_usludze_liczy_sumy_z_wystawienia(cfg, conn):
    """Uwaga 4a: pusta data sprzedaży to data wystawienia, a nie ValueError z `date.fromisoformat`."""
    stan = _stan(cfg, conn, pola={**POLA_VAT, "data_sprzedazy": ""})

    assert stan.bledy == ()
    assert stan.sumy == ("3800,00", "874,00", "4674,00")


def test_waluta_obca_z_art19a_bez_terminu_to_wpis_w_bledach_bez_kursu(cfg, conn):
    """Uwaga 4b: bez terminu nie da się wskazać dnia kursu, więc stan odmawia w polu, a nie rzuca wyjątek."""
    pola = {k: v for k, v in POLA_WDT.items() if k not in _KURSY_WDT}
    pola = {**pola, "usluga_art19a_5pkt4": True, "okres_od": "2026-08-01", "okres_do": "2026-08-25", "termin_platnosci": ""}

    stan = _stan(cfg, conn, pola=pola, pozycje=POZYCJE_WDT)

    assert len(stan.bledy) == 1
    assert stan.sumy is None
    assert stan.potrzebny_kurs is None


def test_odmowa_limitu_sme_w_stanie_to_wpis_w_bledach_a_nie_wyjatek(cfg, conn, monkeypatch):
    """Uwaga 4c: odmowa domenowa z limitu zwolnienia SME trafia do pola formularza, a nie na stronę jako wyjątek.

    Limit SME ma własny test w `test_uslugi_sme.py`, więc tu wyjątek jest podmieniony tym samym typem i kodem
    co w produkcji. Sprawdzane jest mapowanie odmowy na `bledy`."""

    def odmowa_limitu(conn_, dane, numer):
        raise FakturyError("Ta sprzedaż przekroczyłaby limit zwolnienia SME.", kod="sme.limit_przekroczony")

    monkeypatch.setattr(uslugi_sme, "zastosuj_zwolnienie", odmowa_limitu)

    # Zwolnienie SME wymaga trybu zwolniony_113, więc pola i pozycja są zwolnione (stawka zw).
    pozycje_zw = [{"nazwa": "Usługa", "ilosc": "1", "jm": "szt", "cena_netto": "500,00", "stawka_vat": "zw", "zalacznik_15": False}]

    stan = _stan(cfg, conn, pola={**POLA, "zwolnienie_sme_kraj": "DE"}, pozycje=pozycje_zw)

    assert stan.bledy == (("faktura", "Ta sprzedaż przekroczyłaby limit zwolnienia SME."),)
    assert stan.sumy is None


def test_blok_9a_zostaje_takze_przy_brakujacej_odpowiedzi_jst(cfg, conn):
    """Uwaga 5: ostrzeżenie art. 9a zależy od NIP-u nabywcy i configu, nie od tego, czy formularz przechodzi."""
    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = [NIP_NABYWCY]
    pola = {k: v for k, v in POLA_VAT.items() if k not in ("jst", "gv")}

    stan = _stan(cfg, conn, pola=pola)

    assert [pole for pole, _komunikat in stan.bledy] == ["znaczniki JST i GV"]
    assert stan.blok_9a is not None
    assert "9a" in stan.blok_9a


# --- podpis art. 9a i kurs (uwagi 9, 11) ------------------------------------------------------


@pytest.mark.parametrize(
    ("lista_pracodawcow", "oczekiwany"),
    [([NIP_NABYWCY], True), ([], False)],
    ids=["nip-na-liscie-pracodawcow", "lista-pracodawcow-pusta"],
)
def test_blok_9a_zalezy_tylko_od_listy_pracodawcow(cfg, conn, lista_pracodawcow, oczekiwany):
    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = lista_pracodawcow

    stan = _stan(cfg, conn)

    assert stan.bledy == ()
    assert (stan.blok_9a is not None) is oczekiwany


def test_stan_i_podsumowanie_z_tego_samego_formularza_daja_te_same_sumy_mpp_9a_i_oss(cfg, conn):
    cfg.dane_surowe["podatki"]["nip_pracodawcow"] = [NIP_NABYWCY]

    stan = _stan(cfg, conn)
    podsumowanie = polecenia.podsumuj_fakture_z_formularza(
        cfg, conn, kontekst=kontekst_testowy(), nabywca_nip=NIP_NABYWCY, pola=POLA_VAT, pozycje=POZYCJA_SERWIS
    )

    assert stan.sumy == (
        formatuj_kwote(podsumowanie.netto),
        formatuj_kwote(podsumowanie.vat),
        formatuj_kwote(podsumowanie.brutto),
    )
    assert stan.mpp_tekst == podsumowanie.mpp_obowiazkowy_opis
    assert stan.blok_9a == podsumowanie.ostrzezenie_9a
    assert stan.ostrzezenie_oss == podsumowanie.ostrzezenie_oss
    assert stan.blok_9a is not None


def test_potrzebny_kurs_podaje_dzien_powstania_obowiazku_a_nie_dzien_tabeli(cfg, conn):
    """Uwaga 11: `kurs_nbp_pobierz` przyjmuje dzień powstania kursu i sam cofa się o dzień roboczy."""
    pola = {k: v for k, v in POLA_WDT.items() if k not in _KURSY_WDT}

    stan = _stan(cfg, conn, pola=pola, pozycje=POZYCJE_WDT)

    assert stan.potrzebny_kurs == ("VAT", "2026-08-25")


# --- lista stałych klientów (uwaga 7, uwaga 9) ------------------------------------------------


def test_stali_klienci_najnowsi_pierwsi_jeden_wiersz_na_nip_i_najwyzej_20(cfg, conn):
    for i in range(1, 22):
        _fv(cfg, conn, nip=_nip(i), dzien=date(2026, 8, i + 1), nazwa=f"Klient {i}")
    _fv(cfg, conn, nip=_nip(3), dzien=date(2026, 8, 30), nazwa="Klient 3")

    klienci = uslugi_formularz.stali_klienci(conn)

    nipy = [k.nip for k in klienci]
    assert len(klienci) == 20
    assert nipy[:2] == [_nip(3), _nip(21)]
    assert _nip(1) not in nipy
    assert klienci[0].data == date(2026, 8, 30)


def test_stali_klienci_szukaj_po_nip_i_po_nazwie(cfg, conn):
    for i in range(1, 11):
        _fv(cfg, conn, nip=_nip(i), dzien=date(2026, 8, i + 1), nazwa=f"Klient {i}")

    assert [k.nip for k in uslugi_formularz.stali_klienci(conn, szukaj=_nip(7))] == [_nip(7)]
    assert [k.nip for k in uslugi_formularz.stali_klienci(conn, szukaj="Klient 9")] == [_nip(9)]


def test_konsumenci_bez_nip_nie_sa_stalymi_klientami_ani_nie_maja_propozycji(cfg, conn):
    """Uwaga 7: `brak_id` ma pusty NIP, więc wszyscy tacy nabywcy nie mogą się łączyć w jeden wiersz."""
    for nazwa, dzien in (("Anna Konsument", date(2026, 8, 10)), ("Piotr Konsument", date(2026, 8, 12))):
        _fv(
            cfg,
            conn,
            nip="",
            dzien=dzien,
            nazwa=nazwa,
            pola={"nabywca_rodzaj_id": "brak_id"},
        )

    assert _liczba(conn, "SELECT count(*) FROM faktura_sprzedazy WHERE nabywca_nip = ''") == 2
    assert uslugi_formularz.stali_klienci(conn) == ()
    assert uslugi_formularz.propozycja_dla_nabywcy(conn, "", DZIEN) is None


def test_propozycja_z_faktury_w_walucie_obcej_nie_niesie_pozycji(cfg, conn):
    _wystaw(cfg, conn, kontekst_testowy("WDT do propozycji"), pola=POLA_WDT, pozycje=POZYCJE_WDT)

    propozycja = uslugi_formularz.propozycja_dla_nabywcy(conn, NIP_NABYWCY, DZIEN)

    assert propozycja is not None
    assert propozycja.pozycje == ()
    assert "Bez pozycji" in uslugi_formularz.opis_propozycji(propozycja)


def test_propozycja_z_faktury_z_korekta_mowi_o_korekcie(cfg, conn):
    """Uwaga 10: skorygowana faktura nie może wrócić jako czyste źródło, a propozycja ma to powiedzieć."""
    zrodlo = _fv(cfg, conn, nazwa="Serwis Testowy")
    korekta = _fv(cfg, conn, dzien=date(2026, 8, 26), nazwa="Serwis Testowy")
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', numer = 'FK/2026/2', koryguje_fakture_id = ?, typ_korekty = 2 "
        "WHERE id = ?",
        (zrodlo.wystawienie.faktura_id, korekta.wystawienie.faktura_id),
    )

    propozycja = uslugi_formularz.propozycja_dla_nabywcy(conn, NIP_NABYWCY, DZIEN)

    assert propozycja is not None
    assert propozycja.ma_korekte is True
    assert "korektę" in propozycja.zrodlo_tekst
    assert "korekt" in uslugi_formularz.opis_propozycji(propozycja)


def test_opis_propozycji_z_korekta_i_bez_pozycji_wymienia_znaczniki_do_potwierdzenia():
    """Wydruk CLI dla propozycji z korektą: linia o korekcie i wszystkie znaczniki do potwierdzenia."""
    propozycja = uslugi_formularz.PropozycjaFaktury(
        nabywca_nip=NIP_NABYWCY,
        data_sprzedazy=DZIEN,
        miejsce_wystawienia="Warszawa",
        sprzedawca_adres_l1="ul. Testowa 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        usluga_budowlana=False,
        dni_terminu=14,
        pozycje=(),
        do_potwierdzenia=(("GTU", "brak"), ("TP", "nie"), ("JST", "nie"), ("GV", "nie")),
        zrodlo_tekst="jak w FV/2026/1 z 25.08.2026, ma korektę",
        ma_korekte=True,
    )

    wydruk = uslugi_formularz.opis_propozycji(propozycja)

    assert "Bez pozycji" in wydruk
    assert "ma korektę" in wydruk
    assert "JST: nie" in wydruk
    assert "Termin płatności: 14 dni" in wydruk


def test_cli_propozycja_bez_wystawionej_faktury_odmawia_kodem_1(tmp_path, capsys):
    plik = _jdg(tmp_path / "jdg")

    assert main(["--config", str(plik), "faktury", "propozycja", "--nip", _nip(1)]) == 1
    assert "nie ma wystawionej faktury FV" in capsys.readouterr().out
