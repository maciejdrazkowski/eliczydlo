"""Zbiorcze reguły modułu place: kody odmów, które spis programu zbiera z pozostałych kroków."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.place.reguly_choroba import WYBOR_SWIADCZENIA_CHOROBOWEGO
from eliczydlo.moduly.place.reguly_ekwiwalent import (
    WYBOR_EKWIWALENTU,
    WYBOR_TERMIN_EKWIWALENTU,
    WYBOR_TERMIN_WYPLATY,
)
from eliczydlo.moduly.place.reguly_fundusze import WYBOR_FUNDUSZY
from eliczydlo.moduly.place.reguly_kadry import WYBOR_BADAN, WYBOR_REGULAMINOW
from eliczydlo.moduly.place.reguly_koszt_plac import WYBOR_KOSZT_PLAC
from eliczydlo.moduly.place.reguly_macierzynski import WYBOR_WYROWNANIA_MACIERZYNSKIEGO, WYBOR_ZASILKU_MACIERZYNSKIEGO
from eliczydlo.moduly.place.reguly_nierezydent import WYBOR_DYWIDENDY_NIEREZYDENTA, WYBOR_RYCZALTU_NIEREZYDENTA
from eliczydlo.moduly.place.reguly_opieka import WYBOR_ZASILEK_OPIEKUNCZY
from eliczydlo.moduly.place.reguly_platnik import (
    WYBOR_PLATNIKA_ZASILKOW,
    WYBOR_TERMINU_PODATKU,
    WYBOR_WYNAGRODZENIA_PLATNIKA,
)
from eliczydlo.moduly.place.reguly_podatek import WYBOR_RODZAJU_PODATKU, WYBOR_RYCZALTU_12, WYBOR_ZALICZKI
from eliczydlo.moduly.place.reguly_podstawa_zasilku import WYBOR_PODSTAWY_ZASILKU
from eliczydlo.moduly.place.reguly_pozycja import WYBOR_MINIMUM_GODZINOWE, WYBOR_MINIMUM_MIESIECZNE, WYBOR_POZYCJI
from eliczydlo.moduly.place.reguly_ppk import WYBOR_STANU_PPK, WYBOR_UMOWY_PPK, WYBOR_WPLAT_PPK
from eliczydlo.moduly.place.reguly_przychod import WYBOR_KOSZTOW, WYBOR_SAMOCHODU, WYBOR_ZWOLNIENIA_ART21
from eliczydlo.moduly.place.reguly_skladki import SKLADKI_SPOLECZNE
from eliczydlo.moduly.place.reguly_student import WYBOR_STUDENTA
from eliczydlo.moduly.place.reguly_terminy_zgloszen import WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY
from eliczydlo.moduly.place.reguly_tytul import WYBOR_TYTULU
from eliczydlo.moduly.place.reguly_zdrowotna import WYBOR_SKLADKI_ZDROWOTNEJ
from eliczydlo.moduly.place.reguly_zfss import WYBOR_ZFSS
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "place.orzeczenie_otwarte",
    "place.status_naklada_sie",
    "place.status_wycofany",
    "place.powod_pusty",
    "place.zgloszenie_juz_odnotowane",
    "place.zgloszenie_inny_dzien",
    "place.stopa_poza_zakresem",
    "place.stopa_bez_konca",
    "place.stopa_pozniejsza",
    "place.brak_podstawy_innego_tytulu",
    "place.brak_kolejnosci_tytulow",
    "place.zwolnienie_fp_bez_daty",
    "place.student_26",
    "place.umowa_kup",
    "place.umowa_wymiar",
    "place.umowa_norma",
    "place.umowa_skladki",
    "place.umowa_oswiadczenie",
    "place.umowa_pit2",
    "place.kontrakt_menedzerski",
    "place.brak_umowy",
    "place.brak_wymiaru",
    "place.zwolnienie_mlodzi",
    "place.zwolnienie_rok",
    "place.zwolnienie_rok_brak",
    "place.zwolnienie_dane",
    "place.brak_zwolnienia",
    "place.samochod_dni",
    "place.powrot_bez_roku",
    "place.wyplata_przed_miesiacem",
    "place.lista_nie_robocza",
    "place.za_duzo_godzin",
    "place.godziny_ewidencji_ujemne",
    "place.brak_listy",
    "place.brak_pozycji",
    "place.liczba_ubezpieczonych_ujemna",
    "place.brak_liczby_ubezpieczonych",
    "place.kwota_ujemna",
    "place.brak_danych_podstawy",
    "place.brak_pelnego_miesiaca",
    "place.brak_pelnego_miesiaca_zlecenie",
    "place.brak_zmiennych_podobnych",
    "place.za_duzo_miesiecy",
    "place.czas_pracy_niezgodny",
    "place.brak_certyfikatu",
    "place.rezydent",
    "place.dywidenda_brak_powiazania",
    "place.ekwiwalent_godziny",
    "place.brak_normy_dobowej",
    "place.norma_dobowa_bledna",
    "place.dni_pracy_bledne",
    "place.kilka_list_roboczych",
    "place.brak_dnia_wyplaty",
    "place.lista_innego_miesiaca",
    "place.ekwiwalent_brak",
    "place.ppk_wysokosc",
    "place.ppk_bez_umowy",
    "place.ppk_brak_zdarzenia",
    "place.ppk_cofniete",
    "place.ppk_brak_podstawy",
    "place.brak_terminu_skladek",
    "place.zfss_sposob",
    "place.zfss_bez_danych",
    "place.brak_naleznosci_umowy",
    "place.platnikow_pit2",
    "place.kwota_zdrowotnej_ujemna",
    "place.powolanie_ze_skladkami",
    "place.skladki_wieksze_od_przychodu",
    "place.zgloszenie_brak_danych",
    "place.zgloszenie_pesel",
    "place.zgloszenie_zua_bez_spolecznych",
    "place.zgloszenie_zza_ze_spolecznymi",
    "place.zgloszenie_bez_tytulu",
    "place.zgloszenie_brak_przyczyny",
    "place.zgloszenie_brak_ustania",
    "place.zgloszenie_brak_opisu_podstawy",
    "place.zgloszenie_kod_nieznany",
    "place.zwua_wygasniecie_nieobslugiwane",
    "place.zgloszenie_niezgodne",
    "place.zgloszenie_bez_konca_umowy",
    "place.brak_dnia_dowodu",
    "place.brak_terminu_kosztu",
    "place.wniosek_30a_po_terminie",
    "place.wniosek_30a_przed_porodem",
    "place.wymiar_pracy_bledny",
    "place.wymiar_pracy_nie_dotyczy",
    "place.wyrownanie_przed_rokiem",
    "place.wyrownanie_nie_przysluguje",
    "place.wyrownanie_wyplaca_zus",
    "place.brak_czesci_do_wyrownania",
    "place.dziecko_za_duze",
    "place.brak_urodzenia_dziecka",
    "place.urodzenie_nie_dotyczy",
    "place.dni_ujemne",
    "place.okres_poza_miesiacem",
    "place.przelom_roku",
    "place.brak_dni_chorobowych",
    "place.stawka_zakladowa_za_niska",
    "place.chorobowe_bez_skladki",
)

WYBORY: tuple[Wybor[Never], ...] = (
    SKLADKI_SPOLECZNE,
    WYBOR_SKLADKI_ZDROWOTNEJ,
    WYBOR_FUNDUSZY,
    WYBOR_STUDENTA,
    WYBOR_TYTULU,
    WYBOR_POZYCJI,
    WYBOR_MINIMUM_GODZINOWE,
    WYBOR_MINIMUM_MIESIECZNE,
    WYBOR_REGULAMINOW,
    WYBOR_BADAN,
    WYBOR_TERMINU_PODATKU,
    WYBOR_PLATNIKA_ZASILKOW,
    WYBOR_WYNAGRODZENIA_PLATNIKA,
    WYBOR_PODSTAWY_ZASILKU,
    WYBOR_RYCZALTU_NIEREZYDENTA,
    WYBOR_UMOWY_PPK,
    WYBOR_STANU_PPK,
    WYBOR_WPLAT_PPK,
    WYBOR_DYWIDENDY_NIEREZYDENTA,
    WYBOR_EKWIWALENTU,
    WYBOR_TERMIN_EKWIWALENTU,
    WYBOR_TERMIN_WYPLATY,
    WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY,
    WYBOR_SAMOCHODU,
    WYBOR_ZWOLNIENIA_ART21,
    WYBOR_KOSZTOW,
    WYBOR_ZFSS,
    WYBOR_RODZAJU_PODATKU,
    WYBOR_RYCZALTU_12,
    WYBOR_ZALICZKI,
    WYBOR_KOSZT_PLAC,
    WYBOR_ZASILKU_MACIERZYNSKIEGO,
    WYBOR_WYROWNANIA_MACIERZYNSKIEGO,
    WYBOR_ZASILEK_OPIEKUNCZY,
    WYBOR_SWIADCZENIA_CHOROBOWEGO,
)
