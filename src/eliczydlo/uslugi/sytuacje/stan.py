"""Stan podmiotu na dzień: to, co silnik sytuacji czyta, bez zapisu i bez wartości domyślnych.

Każde pole to odczyt z usługi domenowej, liczony najwyżej raz na wykrycie. Brak profilu daje formę `None`
(„nie wiemy”), a nie formę domyślną. Stan nie zapisuje niczego do bazy ani na dysk.
"""

from __future__ import annotations

import calendar
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from functools import cached_property

from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.podatki.momenty import czas_w_polsce
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie


def dzien_okresu(okres: str | None, dzisiaj: date) -> date:
    """Dzień, na który liczy się sytuację okresu: `RRRR-MM` to ostatni dzień miesiąca, `RRRR` to 31.12,
    brak okresu to dzisiaj."""
    if okres is None:
        return dzisiaj
    if len(okres) == 7:
        rok, miesiac = int(okres[:4]), int(okres[5:7])
        return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    return date(int(okres[:4]), 12, 31)


@dataclass(frozen=True)
class DecyzjaSprawy:
    """Ostatnia decyzja w sprawie (`sytuacja_decyzja`): rodzaj, wyjście, dzień zapisu po polsku i obraz, na którym stoi.

    `obraz` to JSON stanu karty z chwili decyzji (fakty, warunki, kwoty, stan prawny, treść wybranego wyjścia)."""

    id: int
    rodzaj: str
    wyjscie: str | None
    dzien: date
    przypomnij_od: date | None
    obraz: str

    @property
    def bez_sygnalu(self) -> bool:
        """Czy decyzja zapadła, gdy wykrywacz już nie widział sprawy (obraz niesie to jako `bez_sygnalu`)."""
        return bool(json.loads(self.obraz).get("bez_sygnalu", False))


class Stan:
    """Odczyt stanu podmiotu dla jednego wykrycia albo jednego otwarcia karty."""

    def __init__(
        self,
        cfg: Konfiguracja,
        conn: sqlite3.Connection,
        dzisiaj: date,
        skrzynka: uslugi_skrzynka.Skrzynka | None = None,
    ) -> None:
        self.cfg = cfg
        self.conn = conn
        self.dzisiaj = dzisiaj
        self._skrzynka_podana = skrzynka

    @cached_property
    def zaleglosci(self) -> uslugi_zaleglosci.Zaleglosci:
        return uslugi_zaleglosci.zaleglosci(self.cfg, self.conn, dzisiaj=self.dzisiaj)

    @cached_property
    def decyzje(self) -> tuple[uslugi_decyzje.DecyzjaOrganu, ...]:
        return uslugi_decyzje.lista(self.conn)

    @cached_property
    def pisma(self) -> list[podatki_ordynacja.Pismo]:
        return podatki_ordynacja.lista_pism(self.conn)

    @cached_property
    def postepowania(self) -> list[podatki_postepowania.Wpis]:
        return podatki_postepowania.lista(self.conn)

    @cached_property
    def zawieszenia(self) -> list[uslugi_zawieszenie.Zawieszenie]:
        return uslugi_zawieszenie.lista(self.conn)

    @cached_property
    def wplaty_vat(self) -> list[podatki_wplaty.Wplata]:
        """Wpłaty VAT z ewidencji, z datami. Czytane raz dla całego stanu, a nie na każdy okres."""
        return podatki_wplaty.lista(self.conn, rodzaj=podatki_wplaty.RODZAJ_VAT)

    @cached_property
    def rozrachunki(self) -> bank_rozrachunki.RaportRozrachunkow:
        return bank_rozrachunki.zbuduj_raport(self.conn, self.dzisiaj)

    @cached_property
    def skrzynka(self) -> uslugi_skrzynka.Skrzynka:
        if self._skrzynka_podana is not None:
            return self._skrzynka_podana
        return uslugi_skrzynka.skrzynka_pracy(self.cfg, self.conn, dzisiaj=self.dzisiaj)

    @cached_property
    def profile(self) -> tuple[podatki_profil.ProfilPodatkowy, ...]:
        """Wszystkie profile jednym odczytem. Forma i status każdego dnia rozstrzyga się w pamięci: zapytanie na dzień
        dawałoby tyle zapytań, ile dni oceny, czyli rosłoby z liczbą miesięcy."""
        return tuple(podatki_profil.lista(self.conn))

    @cached_property
    def okresy_vat(self) -> tuple[podatki_status_vat.OkresVat, ...] | None:
        """Kartoteki statusu VAT (profil JDG i kartoteka spółki) jednym odczytem. `None`, gdy program odmawia ich
        zestawienia, i wtedy każdy dzień to `nieustalony`."""
        try:
            return podatki_status_vat.okresy(self.conn)
        except BladProgramuError:
            return None

    def forma_na(self, dzien: date) -> str | None:
        """Forma podmiotu na `dzien`: `sp_cywilna` i `sp_zoo` z configu, JDG z profilu. Brak profilu to `None`."""
        if self.cfg.forma_prawna in ("sp_cywilna", "sp_zoo"):
            return self.cfg.forma_prawna
        profil = podatki_profil.na_dzien_z_listy(self.profile, dzien)
        if profil is None:
            return None
        if profil.forma_opodatkowania == "ryczalt":
            return "jdg_ryczalt"
        if profil.forma_opodatkowania in ("liniowy", "skala"):
            return "jdg_kpir"
        return None

    def vat_na(self, dzien: date) -> str:
        """Status VAT na `dzien` z kartoteki, która go obejmuje: profilu JDG albo kartoteki spółki.

        Rozstrzygnięcie jest w `podatki.status_vat.na_dzien_z_listy` (ta sama reguła co `na_dzien`), więc obie kartoteki są brane pod uwagę. Brak okresu obejmującego dzień
        albo odmowa programu to `nieustalony`. Status z konfiguracji nie wchodzi: to wartość domyślna."""
        okresy = self.okresy_vat
        if okresy is None:
            return "nieustalony"
        okres = podatki_status_vat.na_dzien_z_listy(okresy, dzien)
        return "nieustalony" if okres is None else okres.status_vat

    def dzien_oceny(self, okres: str) -> date:
        """Dzień, na który ocenia się formę i VAT pozycji JPK za miesiąc `okres`: ostatni dzień tego miesiąca, w którym firma
        była czynna. Przy wyrejestrowaniu w środku miesiąca obowiązek za ten miesiąc trwa, a ostatni dzień by go nie pokazał.
        Gdy żaden dzień nie jest czynny, to ostatni dzień miesiąca."""
        ostatni = dzien_okresu(okres, self.dzisiaj)
        dzien = ostatni
        pierwszy = ostatni.replace(day=1)
        while dzien >= pierwszy:
            if self.vat_na(dzien) == "czynny":
                return dzien
            dzien -= timedelta(days=1)
        return ostatni

    @cached_property
    def _odpowiedzi_spraw(self) -> dict[tuple[str, str], dict[str, str]]:
        """Wszystkie odpowiedzi człowieka jednym odczytem: sprawa -> fakt -> ostatnia wartość. Zapisy dopisują, więc
        późniejszy wiersz tego samego faktu wygrywa."""
        wynik: dict[tuple[str, str], dict[str, str]] = {}
        for karta, klucz, fakt, wartosc in self.conn.execute(
            "SELECT karta, klucz, fakt, wartosc FROM sytuacja_odpowiedz ORDER BY id"
        ).fetchall():
            wynik.setdefault((karta, klucz), {})[fakt] = wartosc
        return wynik

    @cached_property
    def _decyzje_spraw(self) -> dict[tuple[str, str], DecyzjaSprawy]:
        """Ostatnia decyzja każdej sprawy jednym odczytem. Każda nowa decyzja wskazuje poprzednią, więc najwyższe `id`
        to ta, która obowiązuje."""
        wynik: dict[tuple[str, str], DecyzjaSprawy] = {}
        for id_, karta, klucz, rodzaj, wyjscie, zapisano, przypomnij_od, obraz in self.conn.execute(
            "SELECT id, karta, klucz, rodzaj, wyjscie, zapisano_ts, przypomnij_od, obraz "
            "FROM sytuacja_decyzja ORDER BY id"
        ).fetchall():
            wynik[(karta, klucz)] = DecyzjaSprawy(
                id=int(id_),
                rodzaj=rodzaj,
                wyjscie=wyjscie,
                dzien=czas_w_polsce(zapisano).date(),
                przypomnij_od=None if przypomnij_od is None else date.fromisoformat(przypomnij_od),
                obraz=obraz,
            )
        return wynik

    def odpowiedzi(self, karta: str, klucz: str) -> Mapping[str, str]:
        """Ostatnia odpowiedź człowieka na każdy fakt sprawy; pusta, gdy człowiek jeszcze nie odpowiedział."""
        return self._odpowiedzi_spraw.get((karta, klucz), {})

    def decyzja(self, karta: str, klucz: str) -> DecyzjaSprawy | None:
        """Ostatnia decyzja w sprawie albo `None`, gdy nikt jej nie zapisał."""
        return self._decyzje_spraw.get((karta, klucz))

    def sprawy_do_dolozenia(self) -> frozenset[tuple[str, str]]:
        """Sprawy, w które człowiek już wszedł: odpowiedział na pytanie albo zapisał jakąkolwiek decyzję. Silnik
        dokłada je do listy nawet bez sygnału, żeby decyzja nie znikała razem z sygnałem."""
        return frozenset(set(self._odpowiedzi_spraw) | set(self._decyzje_spraw))
