"""Stan podmiotu na dzień: to, co silnik sytuacji czyta, bez zapisu i bez wartości domyślnych.

Każde pole to odczyt z usługi domenowej, liczony najwyżej raz na wykrycie. Brak profilu daje formę `None`
(„nie wiemy”), a nie formę domyślną. Stan nie zapisuje niczego do bazy ani na dysk.
"""

from __future__ import annotations

import calendar
import sqlite3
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
        """Wpłaty VAT z ewidencji, z datami. Czytane raz dla całego stanu, a nie na każdy okres (ruling 19)."""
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
        dawałoby tyle zapytań, ile dni oceny, czyli rosłoby z liczbą miesięcy (uwaga 19)."""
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
