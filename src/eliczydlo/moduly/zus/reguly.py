"""Wybory i kody odmów modułu ZUS właściciela. Zbiorczy plik, który czyta `moduly/spis.py`."""

from __future__ import annotations

from eliczydlo.moduly.zus.dane_fundusze import DaneFunduszy
from eliczydlo.moduly.zus.dane_korekta import DaneKorekty
from eliczydlo.moduly.zus.dane_krus_iwa import DaneIwa, DaneKrus
from eliczydlo.moduly.zus.dane_mzp import DaneLimituMzp, DaneMzp
from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu
from eliczydlo.moduly.zus.dane_przerwy import DaneOpieki, DaneSkutkow
from eliczydlo.moduly.zus.dane_spoleczne import DaneCzesciMiesiaca, DanePodstawy, DaneSkladek, DaneStopyWypadkowej
from eliczydlo.moduly.zus.dane_terminy import DaneChorobowego, DaneTerminu, DaneTerminuMzp, DaneZgloszenia
from eliczydlo.moduly.zus.dane_zgloszenia import DaneZgloszeniaPlatnika
from eliczydlo.moduly.zus.dane_tytul import DaneOkresuTytulu, DaneZbiegu
from eliczydlo.moduly.zus.dane_zdrowotna import (
    DaneKwotowe,
    DaneRokuWspolnika,
    DaneRoczneDochodowe,
    DaneRoczneRyczaltu,
    DaneSkladkiDochodowej,
    DaneSkladkiRyczaltowej,
    DaneZwolnienia,
)
from eliczydlo.moduly.zus.reguly_iwa import (
    KOD_IWA_BEZ_PYTANIA,
    KOD_IWA_BEZ_ZGLOSZEN,
    KOD_IWA_ROK_TRWA,
    WYBOR_IWA,
)
from eliczydlo.moduly.zus.reguly_fundusze import WYBOR_FUNDUSZE_WLASCICIELA
from eliczydlo.moduly.zus.reguly_korekta import KOD_DEKLAROWANA_BEZ_KOREKTY, WYBOR_KOREKTY
from eliczydlo.moduly.zus.reguly_krus import KOD_KRUS_NIE_DLA_SPOLKI, WYBOR_KRUS
from eliczydlo.moduly.zus.reguly_mzp import WYBOR_LIMIT_MZP, WYBOR_PODSTAWA_MZP
from eliczydlo.moduly.zus.reguly_spoleczne import (
    WYBOR_CZESCI_MIESIACA,
    WYBOR_PODSTAWY_SPOLECZNE,
    WYBOR_SKLADKI_MIESIACA,
    WYBOR_STOPA_WYPADKOWEJ,
)
from eliczydlo.moduly.zus.reguly_naleznosci import (
    KOD_ZAWIESZENIA_NAKLADAJA_SIE,
    KOD_ZWROT_PRZEDAWNIONY,
    WYBOR_PRZEDAWNIENIA,
    WYBOR_ZWROTU,
)
from eliczydlo.moduly.zus.reguly_przerwy import (
    KOD_NIEZDOLNOSC_DATY,
    KOD_NIEZDOLNOSC_NAKLADA_SIE,
    KOD_OPIEKA_CZESC_BEZ_KONCA,
    KOD_OPIEKA_NIE_DLA_SPOLKI,
    KOD_OPIEKA_WIEK_DZIECKA,
    KOD_OPIEKA_ZA_DLUGO,
    KOD_OPIEKA_ZA_DUZO_CZESCI,
    KOD_OPIEKA_ZA_KROTKO,
    WYBOR_OPIEKA,
    WYBOR_SKUTKI,
)
from eliczydlo.moduly.zus.reguly_terminy import WYBOR_CHOROBOWEGO, WYBOR_MZP, WYBOR_SKLADEK, WYBOR_ZGLOSZENIA
from eliczydlo.moduly.zus.reguly_zgloszenia import WYBOR_ZGLOSZENIA_PLATNIKA
from eliczydlo.moduly.zus.reguly_tytul import WYBOR_OKRESU_TYTULU, WYBOR_ZBIEGU
from eliczydlo.moduly.zus.reguly_zdrowotna import (
    ZDROWOTNA_KWOTOWA,
    ZDROWOTNA_MIESIAC,
    ZDROWOTNA_MIESIAC_RYCZALT,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
)
from eliczydlo.moduly.zus.reguly_zdrowotna_rok import (
    ZDROWOTNA_ROK,
    ZDROWOTNA_ROK_RYCZALT,
    ZDROWOTNA_WSPOLNIKA_ROKU,
)
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "zus.brak_osoby_platnika",
    "zus.osoba_przy_firmie",
    "zus.mzp_nie_dla_wspolnika",
    "zus.mzp_karta_zwolniona_z_vat",
    "zus.mzp_sa_preferencyjne",
    "zus.mzp_za_malo_dni",
    "zus.mzp_inna_dzialalnosc",
    "zus.mzp_byly_pracodawca",
    "zus.mzp_przychod_ponad_limit",
    "zus.mzp_brak_dochodu",
    "zus.mzp_limit_miesiecy",
    "zus.mzp_brak_okresu",
    "zus.brak_objecia",
    "zus.brak_ulgi",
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
    "zus.zgloszenie_z_przyszlosci",
    "zus.okres_zgloszony",
    "zus.okres_zgloszenia_zla_osoba",
    "zus.zgloszenie_brak_okresu",
    "zus.brak_przyczyny_wyrejestrowania",
    "zus.spolka_cywilna_przez_ceidg",
    "zus.brak_stopy_wypadkowej",
    "zus.stopa_poza_zakresem",
    "zus.dni_poza_miesiacem",
    "zus.brak_podstawy_mzp",
    "zus.podstawa_ponizej_minimum",
    "zus.nieznana_podstawa_reczna",
    "zus.jest_kwota_reczna",
    "zus.dwie_podstawy_w_miesiacu",
    "zus.fundusze_bez_podstawy",
    "zus.podstawa_fp_ujemna",
    KOD_DEKLAROWANA_BEZ_KOREKTY,
    KOD_NIEZDOLNOSC_DATY,
    KOD_NIEZDOLNOSC_NAKLADA_SIE,
    KOD_OPIEKA_CZESC_BEZ_KONCA,
    KOD_OPIEKA_NIE_DLA_SPOLKI,
    KOD_OPIEKA_WIEK_DZIECKA,
    KOD_OPIEKA_ZA_DLUGO,
    KOD_OPIEKA_ZA_DUZO_CZESCI,
    KOD_OPIEKA_ZA_KROTKO,
    KOD_ZAWIESZENIA_NAKLADAJA_SIE,
    KOD_ZWROT_PRZEDAWNIONY,
    KOD_IWA_BEZ_PYTANIA,
    KOD_IWA_BEZ_ZGLOSZEN,
    KOD_IWA_ROK_TRWA,
    KOD_KRUS_NIE_DLA_SPOLKI,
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
    | Wybor[DaneZbiegu]
    | Wybor[DaneSkutkow]
    | Wybor[DaneOpieki]
    | Wybor[DaneRoczneDochodowe]
    | Wybor[DaneRoczneRyczaltu]
    | Wybor[DaneRokuWspolnika]
    | Wybor[DaneMzp]
    | Wybor[DaneLimituMzp]
    | Wybor[DaneZgloszeniaPlatnika]
    | Wybor[DaneKrus]
    | Wybor[DaneIwa]
    | Wybor[DaneStopyWypadkowej]
    | Wybor[DaneCzesciMiesiaca]
    | Wybor[DanePodstawy]
    | Wybor[DaneSkladek]
    | Wybor[DaneFunduszy],
    ...,
] = (
    WYBOR_SKLADEK,
    WYBOR_OKRESU_TYTULU,
    WYBOR_ZBIEGU,
    WYBOR_ZGLOSZENIA,
    WYBOR_ZGLOSZENIA_PLATNIKA,
    WYBOR_MZP,
    WYBOR_PODSTAWA_MZP,
    WYBOR_LIMIT_MZP,
    WYBOR_CHOROBOWEGO,
    WYBOR_KOREKTY,
    WYBOR_PRZEDAWNIENIA,
    WYBOR_ZWROTU,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
    ZDROWOTNA_KWOTOWA,
    ZDROWOTNA_MIESIAC,
    ZDROWOTNA_MIESIAC_RYCZALT,
    WYBOR_SKUTKI,
    WYBOR_OPIEKA,
    WYBOR_KRUS,
    WYBOR_IWA,
    WYBOR_STOPA_WYPADKOWEJ,
    WYBOR_CZESCI_MIESIACA,
    WYBOR_PODSTAWY_SPOLECZNE,
    WYBOR_SKLADKI_MIESIACA,
    WYBOR_FUNDUSZE_WLASCICIELA,
    ZDROWOTNA_ROK,
    ZDROWOTNA_ROK_RYCZALT,
    ZDROWOTNA_WSPOLNIKA_ROKU,
)
