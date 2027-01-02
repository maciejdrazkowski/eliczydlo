"""Sposób: stan na dzień, walidator i odczyt klucza. Wartości oczekiwane są z przykładów 1.1 do 1.29."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from eliczydlo.moduly.doradca.dane_karty import PodstawaKarty
from eliczydlo.moduly.doradca.dane_sposoby import (
    KluczPrzykladu,
    Pomysl,
    Przyklad,
    Sposob,
    WartoscTekstu,
    Werdykt,
    Zakladka,
)
from eliczydlo.moduly.doradca.sposoby import bledy_sposobu, na_dzien, wczytaj, wartosc_klucza, wypelnij
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Tabela, Wartosc, WierszTabeli

PLIK_PROBNY = Path(__file__).resolve().parent / "dane" / "sposoby_probne.toml"
DZIEN = date(2026, 12, 27)
SHA_STARE = "sha-stare"
PODSTAWA_PRZEJSCIOWA = PodstawaKarty(
    Podstawa(eli="DU/1992/86", jednostka="art. 18eb ust. 1", cytat="Próbny przepis przejściowy."),
    (SHA_STARE,),
)


class _Przepisy:
    # Fikcyjne przepisy. Brzmienie nie zmienia się, chyba że test poda `zmiana_od`, wtedy art. 26gb ust. 1 ma inny skrót od tego dnia.
    stan_prawny = date(2026, 12, 27)

    def __init__(self, *, brak_brzmienia: bool = False, zmiana_od: date | None = None) -> None:
        self._brak_brzmienia = brak_brzmienia
        self._zmiana_od = zmiana_od
        okno = Okno(od=date(2026, 1, 1), do=date(2026, 12, 31))
        self._wartosci = {
            "pit.liniowy_stawka": Wartosc("pit.liniowy_stawka", "Stawka liniowa", Decimal("0.19"), Jednostka.ULAMEK, okno, ()),
            "pit.internet_limit": Wartosc("pit.internet_limit", "Limit", Decimal("760"), Jednostka.ZL, okno, ()),
        }
        wiersz_1 = WierszTabeli(
            kod="1",
            nazwa="do 120 000 zł",
            ponad=None,
            do=Decimal("120000"),
            do_wlacznie=True,
            wartosci=(
                Wartosc("stawka", "Stawka", Decimal("0.12"), Jednostka.ULAMEK, okno, ()),
                Wartosc("do", "Próg", Decimal("120000"), Jednostka.ZL, okno, ()),
            ),
        )
        wiersz_2 = WierszTabeli(
            kod="2",
            nazwa="ponad 120 000 zł",
            ponad=Decimal("120000"),
            do=None,
            do_wlacznie=False,
            wartosci=(Wartosc("stawka", "Stawka", Decimal("0.32"), Jednostka.ULAMEK, okno, ()),),
        )
        self._tabele = {
            "pit.skala": Tabela("pit.skala", "Skala", Jednostka.ZL, (wiersz_1, wiersz_2), okno, ()),
        }

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc = self._wartosci[klucz]
        if not wartosc.okno.zawiera(dzien):
            raise Odmowa("przepisy.nie_obowiazuje", "Nie znamy wartości na ten dzień.", "Sprawdź przepis.")
        return wartosc

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        tabela = self._tabele[klucz]
        if not tabela.okno.zawiera(dzien):
            raise Odmowa("przepisy.nie_obowiazuje", "Nie znamy tabeli na ten dzień.", "Sprawdź przepis.")
        return tabela

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        if self._brak_brzmienia:
            raise Odmowa("przepisy.brak_brzmienia", "Nie mamy treści jednostki.", "Sprawdź przepis.")
        zmienione = (
            self._zmiana_od is not None and podstawa.jednostka == "art. 26gb ust. 1" and dzien >= self._zmiana_od
        )
        sha = "sha-nowe" if zmienione else SHA_STARE
        return Brzmienie(
            podstawa=podstawa,
            jednostka=podstawa.jednostka,
            tresc="",
            eli_tekstu=podstawa.eli,
            stan_prawny=dzien,
            sha256=sha,
        )


PRZEPISY = _Przepisy()


def _k(przepisy: _Przepisy) -> Kontekst:
    return cast(Kontekst, SimpleNamespace(przepisy=przepisy))


def _probny(*zmiany: tuple[str, str]) -> Sposob:
    # Zmiany podmieniają tekst pliku, więc `wazna_do` liczy się tak samo jak w katalogu.
    tekst = PLIK_PROBNY.read_text(encoding="utf-8")
    for stara, nowa in zmiany:
        assert stara in tekst, stara
        tekst = tekst.replace(stara, nowa)
    return wczytaj(tekst, "sposoby_probne.toml")[0]


def _na(s: Sposob, dzien: date, koniec: date | None = None, przepisy: _Przepisy = PRZEPISY) -> Pomysl:
    return na_dzien(_k(przepisy), s, dzien, koniec)


P = _probny()
ZMIENIONA_PODSTAWA = PodstawaKarty(P.podstawy[0].podstawa, ("sha-inny",))


def test_przyklad_1_01_sposob_na_dzien_sprawdzenia() -> None:
    w = _na(P, DZIEN)
    assert w.zakladka is Zakladka.MOZNA
    assert w.etykieta == "Działa pod warunkami"
    assert w.komunikat == ""
    assert w.sposob.warunki == P.warunki
    assert w.sposob.kroki == P.kroki
    assert w.sposob.ile_daje == P.ile_daje
    assert w.sposob.za == P.za
    assert w.sposob.obowiazuje_od is None
    assert w.sposob.obowiazuje_do is None


def test_przyklad_1_02_dzien_rowny_wazna_do_jeszcze_mozna() -> None:
    assert P.wazna_do == date(2027, 12, 27)
    w = _na(P, date(2027, 12, 27))
    assert w.zakladka is Zakladka.MOZNA
    assert w.komunikat == ""


def test_przyklad_1_03_po_wazna_do_do_sprawdzenia() -> None:
    w = _na(P, date(2027, 12, 28))
    assert w.zakladka is Zakladka.UWAZAJ
    assert w.etykieta == "Do sprawdzenia"
    assert w.komunikat == "Przepisy sprawdzono 27.12.2026, od tego czasu mogły się zmienić."
    assert (w.sposob.warunki, w.sposob.kroki, w.sposob.ile_daje, w.sposob.za) == ((), (), "", ())
    assert w.sposob.przeciw == P.przeciw
    assert w.sposob.na_2027 == P.na_2027


def test_przyklad_1_04_pusta_krotka_sha_skraca_wazna_do_do_szesciu_miesiecy() -> None:
    bez_sha = _probny((f'sha256 = ["{SHA_STARE}"]', "sha256 = []"))
    assert bez_sha.wazna_do == date(2027, 6, 27)
    assert _na(bez_sha, date(2027, 6, 27)).zakladka is Zakladka.MOZNA
    assert _na(bez_sha, date(2027, 6, 28)).zakladka is Zakladka.UWAZAJ


def test_przyklad_1_05_wazna_do_w_miesiacu_krotszym_daje_ostatni_dzien() -> None:
    s = _probny((f'sha256 = ["{SHA_STARE}"]', "sha256 = []"), ("sprawdzono = 2026-12-27", "sprawdzono = 2026-08-31"))
    assert s.wazna_do == date(2027, 2, 28)


def test_przyklad_1_06_wstrzymane_ma_pierwszy_powod() -> None:
    s = replace(P, wstrzymane="Nie potwierdziliśmy przepisu.")
    w = _na(s, date(2027, 12, 28))
    assert w.komunikat == "Nie potwierdziliśmy przepisu."
    assert w.etykieta == "Do sprawdzenia"
    assert w.sposob.warunki == ()


def test_przyklad_1_07_przed_obowiazuje_od_jeszcze_nie_dziala() -> None:
    s = replace(P, obowiazuje_od=date(2027, 1, 1))
    w = _na(s, date(2026, 12, 31))
    assert w.etykieta == "Jeszcze nie działa"
    assert w.komunikat == "Działa od 1.01.2027."
    assert w.sposob.kroki == ()
    assert w.zakladka is Zakladka.UWAZAJ
    po = _na(s, date(2027, 1, 1))
    assert po.zakladka is Zakladka.MOZNA
    assert po.komunikat == ""


def test_przyklad_1_08_po_koncu_bez_po_koncu_znika_krok() -> None:
    s = replace(P, obowiazuje_do=date(2026, 12, 31))
    assert _na(s, date(2026, 12, 31), koniec=date(2026, 12, 31)).zakladka is Zakladka.MOZNA
    w = _na(s, date(2027, 1, 1), koniec=date(2026, 12, 31))
    assert w.zakladka is Zakladka.UWAZAJ
    assert w.etykieta == "Już nie działa"
    assert w.komunikat == "Działało do 31.12.2026."
    assert w.sposob.kroki == ()
    assert w.sposob.warunki == P.warunki


def test_przyklad_1_09_koniec_i_zmiana_przepisu_daja_powod_trzeci() -> None:
    s = replace(P, obowiazuje_do=date(2026, 12, 31), podstawy=(ZMIENIONA_PODSTAWA,))
    w = _na(s, date(2027, 1, 1), koniec=date(2026, 12, 31))
    assert w.etykieta == "Już nie działa"
    assert w.komunikat == "Działało do 31.12.2026."
    assert (w.sposob.warunki, w.sposob.kroki, w.sposob.ile_daje, w.sposob.za) == ((), (), "", ())


def test_przyklad_1_10_zmiana_brzmienia_do_sprawdzenia() -> None:
    s = replace(P, podstawy=(ZMIENIONA_PODSTAWA,))
    w = _na(s, DZIEN)
    assert w.zakladka is Zakladka.UWAZAJ
    assert w.etykieta == "Do sprawdzenia"
    assert w.komunikat == "Czeka na sprawdzenie, bo zmienił się art. 26gb ust. 1."


def test_przyklad_1_11_skrot_z_krotki_zgodny_z_biezacym_nie_zmienia_sposobu() -> None:
    s = replace(P, podstawy=(PodstawaKarty(P.podstawy[0].podstawa, ("sha-wczesniej", SHA_STARE)),))
    assert _na(s, DZIEN).zakladka is Zakladka.MOZNA


def test_przyklad_1_12_brak_brzmienia_i_pusta_krotka() -> None:
    s = replace(P, podstawy=(PodstawaKarty(P.podstawy[0].podstawa, (SHA_STARE,)),))
    w = _na(s, DZIEN, przepisy=_Przepisy(brak_brzmienia=True))
    assert w.zakladka is Zakladka.UWAZAJ
    assert w.komunikat == "Czeka na sprawdzenie, bo zmienił się art. 26gb ust. 1."
    bez_skrotu = replace(P, podstawy=(PodstawaKarty(P.podstawy[0].podstawa, ()),))
    w2 = _na(bez_skrotu, DZIEN, przepisy=_Przepisy(brak_brzmienia=True))
    assert w2.zakladka is Zakladka.MOZNA
    assert w2.komunikat == ""


def test_przyklad_1_13_nielegalne_ze_zmiana_zachowuje_etykiete() -> None:
    s = replace(P, werdykt=Werdykt.NIELEGALNE, podstawy=(ZMIENIONA_PODSTAWA,))
    w = _na(s, DZIEN)
    assert w.etykieta == "Nielegalne"
    assert w.komunikat == "Czeka na sprawdzenie, bo zmienił się art. 26gb ust. 1."
    assert w.sposob.warunki == ()


def test_przyklad_1_14_pozostale_werdykty_maja_wlasna_etykiete_i_uwazaj() -> None:
    oczekiwane = {
        Werdykt.NIE_OPLACA_SIE: "Nie opłaca się",
        Werdykt.NIE_DZIALA_JUZ: "Już nie działa",
        Werdykt.NIEUSTALONE: "Nieustalone",
    }
    for werdykt, etykieta in oczekiwane.items():
        w = _na(replace(P, werdykt=werdykt), DZIEN)
        assert w.zakladka is Zakladka.UWAZAJ
        assert w.etykieta == etykieta
        assert w.komunikat == ""


def test_przyklad_1_15_dziala_i_sporne_bez_powodu_sa_w_mozna() -> None:
    for werdykt in (Werdykt.DZIALA, Werdykt.SPORNE):
        assert _na(replace(P, werdykt=werdykt), DZIEN).zakladka is Zakladka.MOZNA


def test_przyklad_1_16_nielegalne_z_krokiem_to_blad_kroki() -> None:
    bledy = bledy_sposobu(replace(P, werdykt=Werdykt.NIELEGALNE), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("kroki:")


def test_przyklad_1_17_kwota_bez_przykladu_to_blad_przyklad() -> None:
    bledy = bledy_sposobu(replace(P, ile_daje="3 800 zł", przyklad=None), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("przyklad:")


def test_przyklad_1_18_wstawka_bez_wpisu_i_wpis_bez_uzycia() -> None:
    bledy = bledy_sposobu(replace(P, zdanie="Limit to {limit}."), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("wartosci:")
    wpis = WartoscTekstu("limit", "pit.internet_limit", None)
    bledy = bledy_sposobu(replace(P, wartosci=(wpis,)), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("wartosci:")


def test_przyklad_1_19_nieznany_klucz_wpisu_to_blad_wartosci() -> None:
    wpis = WartoscTekstu("limit", "pit.nie_ma", None)
    bledy = bledy_sposobu(replace(P, zdanie="Limit {limit}.", wartosci=(wpis,)), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("wartosci:")


def test_przyklad_1_20_brak_podstaw_bez_wstrzymania_to_blad() -> None:
    bledy = bledy_sposobu(replace(P, podstawy=(), wstrzymane=""), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("podstawy:")
    assert bledy_sposobu(replace(P, podstawy=(), wstrzymane="Nie potwierdziliśmy."), PRZEPISY) == ()


def test_przyklad_1_21_notatka_robocza_w_warunku_to_blad_z_pozycja() -> None:
    bledy = bledy_sposobu(replace(P, warunki=("Nie sprawdziłem stawki.",)), PRZEPISY)
    assert len(bledy) == 1
    assert bledy[0].startswith("warunki pozycja 1:")


def test_przyklad_1_22_cztery_bledy_karta_daty_zdanie_i_jednostka() -> None:
    s = replace(
        P,
        karty=("Z99",),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        zdanie="",
        podstawy=(PodstawaKarty(Podstawa(eli="DU/1991/350", jednostka="par. 5"), (SHA_STARE,)),),
    )
    bledy = bledy_sposobu(s, PRZEPISY)
    assert sorted(blad.split(":")[0] for blad in bledy) == ["karty", "obowiazuje_od", "podstawy", "zdanie"]


def test_przyklad_1_23_przepis_przejsciowy_czyta_stare_brzmienie() -> None:
    p1 = P.podstawy[0]
    dzien = date(2027, 3, 15)
    przepisy = _Przepisy(zmiana_od=date(2027, 1, 1))
    ze_stan_na = replace(P, podstawy=(p1, PODSTAWA_PRZEJSCIOWA), stan_na=((1, date(2026, 12, 31)),))
    w = _na(ze_stan_na, dzien, przepisy=przepisy)
    assert w.zakladka is Zakladka.MOZNA
    assert w.sposob.kroki == P.kroki
    bez_stan_na = replace(P, podstawy=(p1, PODSTAWA_PRZEJSCIOWA), stan_na=())
    w2 = _na(bez_stan_na, dzien, przepisy=przepisy)
    assert w2.zakladka is Zakladka.UWAZAJ
    assert w2.komunikat == "Czeka na sprawdzenie, bo zmienił się art. 26gb ust. 1."


def test_przyklad_1_24_po_koncu_zostaje_tylko_krok_trzeci() -> None:
    s = replace(P, obowiazuje_do=date(2026, 12, 31), po_koncu="Rozlicz w zeznaniu.", kroki_po_koncu=(3,))
    w = _na(s, date(2027, 1, 1), koniec=date(2026, 12, 31))
    assert w.zakladka is Zakladka.UWAZAJ
    assert w.etykieta == "Już nie działa"
    assert w.komunikat == "Działało do 31.12.2026. Rozlicz w zeznaniu."
    assert w.sposob.kroki == (P.kroki[2],)


def test_przyklad_1_25_po_wazna_do_nie_dopisuje_po_koncu() -> None:
    s = replace(P, obowiazuje_do=date(2026, 12, 31), po_koncu="Rozlicz w zeznaniu.", kroki_po_koncu=(3,))
    w = _na(s, date(2027, 12, 28), koniec=date(2026, 12, 31))
    assert w.komunikat == "Działało do 31.12.2026."
    assert (w.sposob.warunki, w.sposob.kroki, w.sposob.ile_daje, w.sposob.za) == ((), (), "", ())


def test_przyklad_1_26_odczyt_klucza_faktu_i_komorki_tabeli() -> None:
    dzien = date(2026, 12, 31)
    assert wartosc_klucza(PRZEPISY, "pit.liniowy_stawka", dzien).wartosc == Decimal("0.19")
    assert wartosc_klucza(PRZEPISY, "pit.skala/1/stawka", dzien).wartosc == Decimal("0.12")
    assert wartosc_klucza(PRZEPISY, "pit.skala/2/stawka", dzien).wartosc == Decimal("0.32")
    assert wartosc_klucza(PRZEPISY, "pit.skala/1/do", dzien).wartosc == Decimal("120000")


def test_przyklad_1_27_cztery_bledy_klucza_przykladu() -> None:
    przyklad = Przyklad(
        dzien=date(2026, 12, 31),
        klucze=(
            KluczPrzykladu("pit.skala", None),
            KluczPrzykladu("pit.skala/3/stawka", None),
            KluczPrzykladu("pit.skala/1", None),
            KluczPrzykladu("rdzen.termin_zaplaty", None),
        ),
    )
    bledy = bledy_sposobu(replace(P, przyklad=przyklad, ile_daje="Próbna kwota."), PRZEPISY)
    assert len(bledy) == 4
    assert all(blad.startswith("przyklad:") for blad in bledy)


def test_przyklad_1_28_wstawka_z_dniem_wartosci_i_bez_niego() -> None:
    tekst = "Limit to {limit}."
    z_dniem = (WartoscTekstu("limit", "pit.internet_limit", date(2026, 12, 31)),)
    bez_dnia = (WartoscTekstu("limit", "pit.internet_limit", None),)
    assert wypelnij(tekst, z_dniem, PRZEPISY, date(2027, 3, 15)) == "Limit to 760,00 zł."
    assert wypelnij(tekst, bez_dnia, PRZEPISY, date(2027, 3, 15)) == "Limit to (tej kwoty program jeszcze nie zna)."
    assert bledy_sposobu(replace(P, zdanie=tekst, wartosci=z_dniem), PRZEPISY) == ()


def test_przyklad_1_29_stan_na_i_koniec_maja_cztery_bledy() -> None:
    d = date(2026, 12, 31)
    s = replace(
        P,
        podstawy=(P.podstawy[0], PODSTAWA_PRZEJSCIOWA),
        stan_na=((1, d), (2, d), (5, d)),
        po_koncu="Rozlicz w zeznaniu.",
        kroki_po_koncu=(9,),
    )
    bledy = bledy_sposobu(s, PRZEPISY)
    assert sorted(blad.split(":")[0] for blad in bledy) == ["kroki_po_koncu", "po_koncu", "stan_na", "stan_na"]


def test_plik_probny_przechodzi_walidator() -> None:
    assert bledy_sposobu(P, PRZEPISY) == ()
    assert P.wazna_do == date(2027, 12, 27)
    assert P.stan_na == ()
