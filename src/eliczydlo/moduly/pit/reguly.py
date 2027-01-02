"""Reguły podatku rocznego PIT: wybór skali albo liniowego, a dla pozostałych form odmowa z powodem."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit import (
    reguly_br,
    reguly_danina,
    reguly_data_przychodu,
    reguly_dzieci,
    reguly_forma,
    reguly_informacje,
    reguly_inwestycje,
    reguly_inwestycje_utrata,
    reguly_ipbox,
    reguly_kasowa,
    reguly_koszt,
    reguly_kwota_przychodu,
    reguly_kwoty_zeznania,
    reguly_odliczenia,
    reguly_platnosci,
    reguly_przychod,
    reguly_rozwojowe,
    reguly_termin,
    reguly_ulgi_asi_terminal,
    reguly_ulgi_domy,
    reguly_ulgi_firmy,
    reguly_ulgi_przychody,
    reguly_ulgi_wot_roboty,
    reguly_uproszczone,
    reguly_waluty,
    reguly_wplata,
    reguly_wspolne_rozliczenie,
    reguly_wydatki,
    reguly_zagranica_opp,
    reguly_zeznanie_wybory,
    reguly_zle_dlugi,
    reguly_zwolnienia,
    reguly_zwolnienie,
)
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_br import KosztyBr, OddanieZwrotu, UlgaBr, ZwrotBr
from eliczydlo.moduly.pit.dane_danina import DaneDaniny
from eliczydlo.moduly.pit.dane_data_przychodu import DanePrzychodu
from eliczydlo.moduly.pit.dane_przychod import DanePrzychoduInnego
from eliczydlo.moduly.pit.dane_rozwojowe import DaneKosztuRozwojowego
from eliczydlo.moduly.pit.dane_dzieci import DaneUlgiNaDzieci
from eliczydlo.moduly.pit.dane_forma import DaneFormy
from eliczydlo.moduly.pit.dane_informacje import DaneDochoduZInformacji
from eliczydlo.moduly.pit.dane_inwestycje import DaneZwolnieniaInwestycji
from eliczydlo.moduly.pit.dane_ipbox import DaninaIp, IpBox, UtrataPrawa
from eliczydlo.moduly.pit.dane_kasowa import DaneKosztuKasowego, DaneMetodyKasowej, DanePrzychoduKasowego
from eliczydlo.moduly.pit.dane_koszt import DaneKosztu
from eliczydlo.moduly.pit.dane_kwota_przychodu import DaneKwotyPrzychodu
from eliczydlo.moduly.pit.dane_kwoty_zeznania import DaneDarowizny, DaneZwrotow
from eliczydlo.moduly.pit.dane_odliczenia import DaneIkze, DaneOdliczen, DaneRehabilitacji
from eliczydlo.moduly.pit.dane_platnosci import DanePlatnosci
from eliczydlo.moduly.pit.dane_termin import DaneTerminuZeznania, DaneUrzeduZeznania
from eliczydlo.moduly.pit.dane_uproszczone import DaneUproszczonej
from eliczydlo.moduly.pit.dane_wplata import DaneKwartalnych, DaneWplaty
from eliczydlo.moduly.pit.dane_waluty import DanePrzeliczenia, DaneRoznicyKursowej
from eliczydlo.moduly.pit.dane_wspolne import DaneDzieci, DanePrawa, DaneWspolne
from eliczydlo.moduly.pit.dane_wydatki import DaneNabytejWierzytelnosci, DaneWydatku
from eliczydlo.moduly.pit.dane_zagranica_opp import DaneAbolicji, DaneOpp
from eliczydlo.moduly.pit.dane_zle_dlugi import DanePozycjiDlugu, DaneWarunkow, DaneZlychDlugow
from eliczydlo.moduly.pit.dane_zwolnienia import DaneKosztowPracowniczych, DaneZwolnienia
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    DaneAsi,
    DaneDoliczeniaTermo,
    DaneDoliczeniaZabytki,
    DaneEkspansja,
    DanePrototyp,
    DaneRobotyzacja,
    DaneSponsoring,
    DaneTermo,
    DaneTerminal,
    DaneWot,
    DaneWzrostu,
    DaneZabytki,
    DaneZbyciaAsi,
    DaneZbyciaRobota,
)
from eliczydlo.moduly.pit.dane_zapis_zwolnienia import KODY_ODMOW as KODY_ZAPISU_ZWOLNIENIA
from eliczydlo.moduly.pit.dane_zwolnienie import DaneDoliczenia, DaneUtraty, DaneZwolnieniaZZaliczek
from eliczydlo.moduly.pit.reguly_podatek import podatek_liniowy, podatek_skala
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny, od którego działają jednostki tej reguły; rok 2025 i wcześniej zostaje bez reguły.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.liniowy_nie_laczy",
    *reguly_br.KODY_ODMOW,
    *reguly_danina.KODY_ODMOW,
    *reguly_data_przychodu.KODY_ODMOW,
    *reguly_ipbox.KODY_ODMOW,
    *reguly_kasowa.KODY_ODMOW,
    *reguly_dzieci.KODY_ODMOW,
    *reguly_forma.KODY_ODMOW,
    *reguly_odliczenia.KODY_ODMOW,
    *reguly_platnosci.KODY_ODMOW,
    *reguly_informacje.KODY_ODMOW,
    *reguly_wydatki.KODY_ODMOW,
    *reguly_waluty.KODY_ODMOW,
    *reguly_wspolne_rozliczenie.KODY_ODMOW,
    *reguly_przychod.KODY_ODMOW,
    *reguly_zagranica_opp.KODY_ODMOW,
    *reguly_zeznanie_wybory.KODY_ODMOW,
    *reguly_zle_dlugi.KODY_ODMOW,
    *reguly_zwolnienia.KODY_ODMOW,
    *reguly_zwolnienie.KODY_ODMOW,
    *KODY_ZAPISU_ZWOLNIENIA,
    *reguly_inwestycje.KODY_ODMOW,
    *reguly_inwestycje_utrata.KODY_ODMOW,
    *reguly_koszt.KODY_ODMOW,
    *reguly_rozwojowe.KODY_ODMOW,
    *reguly_kwota_przychodu.KODY_ODMOW,
    *reguly_kwoty_zeznania.KODY_ODMOW,
    *reguly_termin.KODY_ODMOW,
    *reguly_ulgi_firmy.KODY_ODMOW,
    *reguly_ulgi_domy.KODY_ODMOW,
    *reguly_uproszczone.KODY_ODMOW,
    *reguly_wplata.KODY_ODMOW,
)

PODATEK_ROCZNY = Wybor[DanePodatku](
    klucz="pit.podatek_roczny",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), podatek_skala, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), podatek_liniowy, Okno(OD, None)),
        brak_ryczalt(OD),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[
    Wybor[DanePodatku]
    | Wybor[KosztyBr]
    | Wybor[DaneUlgiNaDzieci]
    | Wybor[UlgaBr]
    | Wybor[ZwrotBr]
    | Wybor[IpBox]
    | Wybor[UtrataPrawa]
    | Wybor[DaninaIp]
    | Wybor[DaneDaniny]
    | Wybor[OddanieZwrotu]
    | Wybor[DaneIkze]
    | Wybor[DaneOdliczen]
    | Wybor[DaneRehabilitacji]
    | Wybor[DanePlatnosci]
    | Wybor[DaneDochoduZInformacji]
    | Wybor[DaneWydatku]
    | Wybor[DaneNabytejWierzytelnosci]
    | Wybor[DaneMetodyKasowej]
    | Wybor[DanePrzychoduKasowego]
    | Wybor[DaneKosztuKasowego]
    | Wybor[DanePrzeliczenia]
    | Wybor[DaneRoznicyKursowej]
    | Wybor[DanePrzychodu]
    | Wybor[DanePrzychoduInnego]
    | Wybor[DaneWarunkow]
    | Wybor[DanePozycjiDlugu]
    | Wybor[DaneZlychDlugow]
    | Wybor[DaneAbolicji]
    | Wybor[DaneOpp]
    | Wybor[DaneZwolnieniaInwestycji]
    | Wybor[DaneKosztu]
    | Wybor[DaneKosztuRozwojowego]
    | Wybor[DaneKwotyPrzychodu]
    | Wybor[DanePrawa]
    | Wybor[DaneWspolne]
    | Wybor[DaneDzieci]
    | Wybor[DaneUproszczonej]
    | Wybor[DaneFormy]
    | Wybor[DaneDarowizny]
    | Wybor[DaneZwrotow]
    | Wybor[DaneWplaty]
    | Wybor[DaneKwartalnych]
    | Wybor[DaneZwolnienia]
    | Wybor[DaneKosztowPracowniczych]
    | Wybor[DaneTerminuZeznania]
    | Wybor[DaneUrzeduZeznania]
    | Wybor[DaneZwolnieniaZZaliczek]
    | Wybor[DaneUtraty]
    | Wybor[DaneDoliczenia]
    | Wybor[DanePrototyp]
    | Wybor[DaneEkspansja]
    | Wybor[DaneWzrostu]
    | Wybor[DaneSponsoring]
    | Wybor[DaneTermo]
    | Wybor[DaneDoliczeniaTermo]
    | Wybor[DaneZabytki]
    | Wybor[DaneDoliczeniaZabytki]
    | Wybor[DaneAsi]
    | Wybor[DaneZbyciaAsi]
    | Wybor[DaneTerminal]
    | Wybor[DaneWot]
    | Wybor[DaneRobotyzacja]
    | Wybor[DaneZbyciaRobota],
    ...,
] = (
    PODATEK_ROCZNY,
    *reguly_br.WYBORY,
    *reguly_danina.WYBORY,
    *reguly_ipbox.WYBORY,
    *reguly_dzieci.WYBORY,
    *reguly_forma.WYBORY,
    *reguly_odliczenia.WYBORY,
    *reguly_platnosci.WYBORY,
    reguly_informacje.DOCHOD_Z_INFORMACJI,
    *reguly_wydatki.WYBORY,
    *reguly_kasowa.WYBORY,
    *reguly_waluty.WYBORY,
    *reguly_wspolne_rozliczenie.WYBORY,
    *reguly_data_przychodu.WYBORY,
    *reguly_przychod.WYBORY,
    *reguly_zagranica_opp.WYBORY,
    *reguly_zle_dlugi.WYBORY,
    *reguly_zwolnienia.WYBORY,
    *reguly_zwolnienie.WYBORY,
    *reguly_inwestycje.WYBORY,
    *reguly_inwestycje_utrata.WYBORY,
    *reguly_koszt.WYBORY,
    *reguly_rozwojowe.WYBORY,
    *reguly_kwota_przychodu.WYBORY,
    *reguly_kwoty_zeznania.WYBORY,
    *reguly_termin.WYBORY,
    *reguly_uproszczone.WYBORY,
    *reguly_wplata.WYBORY,
    *reguly_ulgi_firmy.WYBORY,
    *reguly_ulgi_przychody.WYBORY,
    *reguly_ulgi_asi_terminal.WYBORY,
    *reguly_ulgi_domy.WYBORY,
    *reguly_ulgi_wot_roboty.WYBORY,
)
