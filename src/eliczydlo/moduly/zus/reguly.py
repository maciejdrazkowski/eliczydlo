"""Wybory i kody odmów modułu ZUS właściciela. Zbiorczy plik, który czyta `moduly/spis.py`."""

from __future__ import annotations

from eliczydlo.moduly.zus.dane_korekta import DaneKorekty
from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu
from eliczydlo.moduly.zus.dane_terminy import DaneChorobowego, DaneTerminu, DaneTerminuMzp, DaneZgloszenia
from eliczydlo.moduly.zus.dane_tytul import DaneOkresuTytulu, DaneZbiegu
from eliczydlo.moduly.zus.dane_zdrowotna import DaneKwotowe, DaneSkladkiDochodowej, DaneSkladkiRyczaltowej, DaneZwolnienia
from eliczydlo.moduly.zus.reguly_korekta import KOD_DEKLAROWANA_BEZ_KOREKTY, WYBOR_KOREKTY
from eliczydlo.moduly.zus.reguly_naleznosci import (
    KOD_ZAWIESZENIA_NAKLADAJA_SIE,
    KOD_ZWROT_PRZEDAWNIONY,
    WYBOR_PRZEDAWNIENIA,
    WYBOR_ZWROTU,
)
from eliczydlo.moduly.zus.reguly_terminy import WYBOR_CHOROBOWEGO, WYBOR_MZP, WYBOR_SKLADEK, WYBOR_ZGLOSZENIA
from eliczydlo.moduly.zus.reguly_tytul import WYBOR_OKRESU_TYTULU, WYBOR_ZBIEGU
from eliczydlo.moduly.zus.reguly_zdrowotna import (
    ZDROWOTNA_KWOTOWA,
    ZDROWOTNA_MIESIAC,
    ZDROWOTNA_MIESIAC_RYCZALT,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
)
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "zus.brak_osoby_platnika",
    "zus.osoba_przy_firmie",
    "zus.mzp_nie_dla_wspolnika",
    "zus.zdrowotna_przychod_nieznany",
    "zus.brak_osoby",
    "zus.drugi_wlasciciel",
    "zus.okres_nachodzi",
    "zus.brak_dnia_zgloszenia",
    "zus.chorobowe_przed_zgloszeniem",
    "zus.objecie_przed_zgloszeniem",
    "zus.miesiac_od_pierwszego",
    "zus.kod_tytulu",
    "zus.wspolnik_koniec_okresu",
    "zus.podstawa_brak_kwoty",
    "zus.brak_wspolnika_wspolpracujacej",
    "zus.wspolpracuje_z_zla_osoba",
    "zus.wspolpracuje_z_zbedne",
    "zus.wplaty_bez_okresu",
    "zus.wplata_bez_podzialu",
    "zus.wplata_i_reczna",
    "zus.wplaty_wspolnika_miesiac",
    "zus.zdrowotna_kwota_ujemna",
    "zus.zdrowotna_okres_wpisu",
    "zus.zdrowotna_poprzedni_rok_okres",
    "zus.brak_dnia_zlecenia",
    "zus.brak_wyboru_tytulu",
    "zus.brak_prawa_do_swiadczenia",
    "zus.brak_rodzaju_renty",
    "zus.brak_odpowiedzi",
    "zus.chorobowe_bez_obowiazku",
    KOD_DEKLAROWANA_BEZ_KOREKTY,
    KOD_ZAWIESZENIA_NAKLADAJA_SIE,
    KOD_ZWROT_PRZEDAWNIONY,
)

WYBORY: tuple[
    Wybor[DaneTerminu]
    | Wybor[DaneZgloszenia]
    | Wybor[DaneTerminuMzp]
    | Wybor[DaneChorobowego]
    | Wybor[DaneZwolnienia]
    | Wybor[DaneKwotowe]
    | Wybor[DaneSkladkiDochodowej]
    | Wybor[DaneSkladkiRyczaltowej]
    | Wybor[DaneKorekty]
    | Wybor[DanePrzedawnienia]
    | Wybor[DaneZwrotu]
    | Wybor[DaneOkresuTytulu]
    | Wybor[DaneZbiegu],
    ...,
] = (
    WYBOR_SKLADEK,
    WYBOR_OKRESU_TYTULU,
    WYBOR_ZBIEGU,
    WYBOR_ZGLOSZENIA,
    WYBOR_MZP,
    WYBOR_CHOROBOWEGO,
    WYBOR_KOREKTY,
    WYBOR_PRZEDAWNIENIA,
    WYBOR_ZWROTU,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
    ZDROWOTNA_KWOTOWA,
    ZDROWOTNA_MIESIAC,
    ZDROWOTNA_MIESIAC_RYCZALT,
)
