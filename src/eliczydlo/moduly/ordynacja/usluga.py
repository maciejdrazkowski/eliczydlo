"""Usługa ordynacji podatkowej: składa funkcje z plików tematycznych."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.reguly_korekta import KODY_ODMOW as KODY_ODMOW_KOREKTA
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import KODY_ODMOW as KODY_ODMOW_PISMO_TERMIN
from eliczydlo.moduly.ordynacja.usluga_decyzja import KODY_ODMOW as KODY_ODMOW_DECYZJA
from eliczydlo.moduly.ordynacja.usluga_decyzja import decyzje as decyzje
from eliczydlo.moduly.ordynacja.usluga_decyzja import decyzje_ulgi as decyzje_ulgi
from eliczydlo.moduly.ordynacja.usluga_decyzja import objete_decyzja as objete_decyzja
from eliczydlo.moduly.ordynacja.usluga_decyzja import okres_zobowiazania as okres_zobowiazania
from eliczydlo.moduly.ordynacja.usluga_decyzja import rata as rata
from eliczydlo.moduly.ordynacja.usluga_decyzja import raty as raty
from eliczydlo.moduly.ordynacja.usluga_decyzja import zapisz_decyzje as zapisz_decyzje
from eliczydlo.moduly.ordynacja.usluga_decyzja import zaplacono_ratami as zaplacono_ratami
from eliczydlo.moduly.ordynacja.usluga_decyzja import zobowiazania_rat as zobowiazania_rat
from eliczydlo.moduly.ordynacja.usluga_mdr import KODY_ODMOW as KODY_ODMOW_MDR
from eliczydlo.moduly.ordynacja.usluga_pelnomocnictwo import KODY_ODMOW as KODY_ODMOW_PELNOMOCNICTWA
from eliczydlo.moduly.ordynacja.usluga_umorzenie import KODY_ODMOW as KODY_ODMOW_UMORZENIA
from eliczydlo.moduly.ordynacja.usluga_pelnomocnictwo import dodaj_pelnomocnictwo as dodaj_pelnomocnictwo
from eliczydlo.moduly.ordynacja.usluga_pelnomocnictwo import pelnomocnictwa as pelnomocnictwa
from eliczydlo.moduly.ordynacja.usluga_pelnomocnictwo import pelnomocnictwo_do_deklaracji as pelnomocnictwo_do_deklaracji
from eliczydlo.moduly.ordynacja.usluga_pelnomocnictwo import wycofaj_pelnomocnictwo as wycofaj_pelnomocnictwo
from eliczydlo.moduly.ordynacja.usluga_pelnomocnictwo import zakoncz_pelnomocnictwo as zakoncz_pelnomocnictwo
from eliczydlo.moduly.ordynacja.usluga_handlowe import KODY_ODMOW as KODY_ODMOW_HANDLOWE
from eliczydlo.moduly.ordynacja.usluga_handlowe import dlug_handlowy as dlug_handlowy
from eliczydlo.moduly.ordynacja.usluga_korekta import prawo_do_korekty as prawo_do_korekty
from eliczydlo.moduly.ordynacja.usluga_korekta import sprawdz_korekte as sprawdz_korekte
from eliczydlo.moduly.ordynacja.usluga_naleznosci import KODY_ODMOW as KODY_ODMOW_NALEZNOSCI
from eliczydlo.moduly.ordynacja.usluga_odsetki import KODY_ODMOW as KODY_ODMOW_ODSETKI
from eliczydlo.moduly.ordynacja.usluga_odsetki import odsetki_za_zwloke as odsetki_za_zwloke
from eliczydlo.moduly.ordynacja.usluga_naleznosci import koszty_egzekucji as koszty_egzekucji
from eliczydlo.moduly.ordynacja.usluga_naleznosci import odsetki_stale as odsetki_stale
from eliczydlo.moduly.ordynacja.usluga_naleznosci import odsetki_ustawowe as odsetki_ustawowe
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import KODY_ODMOW as KODY_ODMOW_KOSZT_RAT
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import dzien_bez_odsetek as dzien_bez_odsetek
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import dzienny_koszt as dzienny_koszt
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import koszt_rat as koszt_rat
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import plan_rat as plan_rat
from eliczydlo.moduly.ordynacja.usluga_oprocentowanie import oprocentowanie_nadplaty as oprocentowanie_nadplaty
from eliczydlo.moduly.ordynacja.usluga_pisma import KODY_ODMOW as KODY_ODMOW_PISMA
from eliczydlo.moduly.ordynacja.usluga_pisma import dowod_odpowiedzi as dowod_odpowiedzi
from eliczydlo.moduly.ordynacja.usluga_pisma import lista_pism as lista_pism
from eliczydlo.moduly.ordynacja.usluga_pisma import odbierz_pismo as odbierz_pismo
from eliczydlo.moduly.ordynacja.usluga_pisma import pisma as pisma
from eliczydlo.moduly.ordynacja.usluga_pisma import podglad_zapisz_pismo as podglad_zapisz_pismo
from eliczydlo.moduly.ordynacja.usluga_pisma import podpowiedzi_organow as podpowiedzi_organow
from eliczydlo.moduly.ordynacja.usluga_pisma import wycofaj_pismo as wycofaj_pismo
from eliczydlo.moduly.ordynacja.usluga_pisma import wycofaj_zgode as wycofaj_zgode
from eliczydlo.moduly.ordynacja.usluga_pisma import zalatw_pismo as zalatw_pismo
from eliczydlo.moduly.ordynacja.usluga_pisma import zapisz_odpowiedz as zapisz_odpowiedz
from eliczydlo.moduly.ordynacja.usluga_pisma import zapisz_pismo as zapisz_pismo
from eliczydlo.moduly.ordynacja.usluga_pisma import zapisz_zgode as zapisz_zgode
from eliczydlo.moduly.ordynacja.usluga_pisma import zobowiazania_pism as zobowiazania_pism
from eliczydlo.moduly.ordynacja.usluga_pismo_termin import zachowanie_terminu as zachowanie_terminu
from eliczydlo.moduly.ordynacja.usluga_postepowania import KODY_ODMOW as KODY_ODMOW_POSTEPOWANIA
from eliczydlo.moduly.ordynacja.usluga_postepowania import lista_postepowan as lista_postepowan
from eliczydlo.moduly.ordynacja.usluga_postepowania import postepowania as postepowania
from eliczydlo.moduly.ordynacja.usluga_sprawozdanie import KODY_ODMOW as KODY_ODMOW_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.usluga_sprawozdanie import zobowiazania_sprawozdania as zobowiazania_sprawozdania
from eliczydlo.moduly.ordynacja.usluga_terminy import KODY_ODMOW as KODY_ODMOW_TERMINY
from eliczydlo.moduly.ordynacja.usluga_wplata import KODY_ODMOW as KODY_ODMOW_WPLATA
from eliczydlo.moduly.ordynacja.usluga_wplata import dane_wplaty as dane_wplaty
from eliczydlo.moduly.ordynacja.usluga_wplata import dane_wplaty_z_symbolem as dane_wplaty_z_symbolem
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import KODY_ODMOW as KODY_ODMOW_ZALICZENIA
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import forma_zaplaty as forma_zaplaty
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import stan_dlugu as stan_dlugu
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import zalicz_wplate as zalicz_wplate
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    *KODY_ODMOW_HANDLOWE,
    *KODY_ODMOW_NALEZNOSCI,
    *KODY_ODMOW_ODSETKI,
    *KODY_ODMOW_POSTEPOWANIA,
    *KODY_ODMOW_SPRAWOZDANIA,
    *KODY_ODMOW_TERMINY,
    *KODY_ODMOW_ZALICZENIA,
    *KODY_ODMOW_PISMO_TERMIN,
    *KODY_ODMOW_PISMA,
    *KODY_ODMOW_KOREKTA,
    *KODY_ODMOW_WPLATA,
    *KODY_ODMOW_DECYZJA,
    *KODY_ODMOW_PELNOMOCNICTWA,
    *KODY_ODMOW_MDR,
    *KODY_ODMOW_UMORZENIA,
    *KODY_ODMOW_KOSZT_RAT,
)


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Każda część zobowiązań ma własny plik i własne źródło w spisie, więc ta funkcja tylko skleja części.
    return zobowiazania_sprawozdania(k, okres)
