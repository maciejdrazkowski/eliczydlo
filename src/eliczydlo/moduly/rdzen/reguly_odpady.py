"""Reguły odpadów i BDO: ewidencja odpadów roku, wpis do rejestru, sprawozdanie roczne i zakończenie działalności."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_odpady import DaneBdo, DaneZakonczeniaBdo, MasaOdpadu
from eliczydlo.moduly.rdzen.podstawy import (
    ODPADY_50_1_5_B,
    ODPADY_50_1_5_E,
    ODPADY_50_2,
    ODPADY_51_1_1,
    ODPADY_51_1_2,
    ODPADY_60_1,
    ODPADY_66_1,
    ODPADY_66_4_1_A,
    ODPADY_66_4_4,
    ODPADY_71_1_A,
    ODPADY_71_1_B,
    ODPADY_71_2,
    ODPADY_76_3,
    ODPADY_BEZ_EWIDENCJI_1,
    ODPADY_BEZ_EWIDENCJI_3,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

TABELA_ZWOLNIEN = "rdzen.odpady_bez_ewidencji"
SYMBOL_BEZ_OGRANICZEN = "bez_ograniczen"
PRZEPIS_SPRAWOZDANIA = "rdzen.termin_sprawozdania_bdo"
PRZEPIS_WYKRESLENIA = "rdzen.termin_wykreslenia_bdo"
PRZEPIS_SPRAWOZDANIA_KONIEC = "rdzen.termin_sprawozdania_bdo_koniec"
PRZEPIS_UPROSZCZONA_NIEBEZPIECZNE = "rdzen.odpady_uproszczona_niebezpieczne"
PRZEPIS_UPROSZCZONA_INNE = "rdzen.odpady_uproszczona_inne"

# Obowiązki BDO są od roku 2025, a zakończenie działalności od nowelizacji z 7.07.2023.
DZIEN_OBOWIAZKOW_OD = date(2025, 1, 1)
DZIEN_ZAKONCZENIA_OD = date(2023, 7, 7)

# Kody odmów usługi i walidacji, które ten moduł zgłasza.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.bledny_kod_odpadu",
    "rdzen.masa_bledna",
    "rdzen.odpad_juz_wpisany",
    "rdzen.kwota_bledna",
    "rdzen.dzien_z_przyszlosci",
)


def obowiazki_bdo(r: Rachunek, d: DaneBdo) -> Obliczenie:
    # Odpad komunalny nie wchodzi do ewidencji (art. 66 ust. 4 pkt 1 lit. a), ale jego masa trafia do śladu.
    odpady = tuple(sorted(d.odpady, key=lambda odpad: odpad.kod))
    masy = tuple(
        r.dana(f"masa.{odpad.kod}", f"Masa odpadu {odpad.kod} w kilogramach", odpad.masa_kg, Jednostka.KILOGRAMY)
        for odpad in odpady
    )
    ewidencja_wytworcy = False
    for odpad, masa in zip(odpady, masy, strict=True):
        if odpad.komunalny:
            continue
        if not _zwolniony(r, odpad, masa):
            ewidencja_wytworcy = True
    # Sumy do art. 71 liczą też odpady zwolnione z ewidencji, bo to odczyt ostrożniejszy (założenie z opisu kroku).
    niebezpieczne = tuple(masa for odpad, masa in zip(odpady, masy, strict=True) if odpad.niebezpieczny)
    inne = tuple(
        masa
        for odpad, masa in zip(odpady, masy, strict=True)
        if not odpad.niebezpieczny and not odpad.komunalny
    )
    suma_niebezpieczne = r.suma("suma_niebezpieczne", "Suma odpadów niebezpiecznych", *niebezpieczne, jednostka=Jednostka.KILOGRAMY)
    suma_inne = r.suma("suma_inne", "Suma pozostałych odpadów niekomunalnych", *inne, jednostka=Jednostka.KILOGRAMY)
    niebezpieczne_ok = r.porownaj(
        "uproszczona_niebezpieczne",
        "Odpady niebezpieczne nie więcej niż próg uproszczonej ewidencji",
        suma_niebezpieczne,
        Relacja.NIE_WIEKSZE,
        r.przepis(PRZEPIS_UPROSZCZONA_NIEBEZPIECZNE),
        (ODPADY_71_1_A,),
    )
    inne_ok = r.porownaj(
        "uproszczona_inne",
        "Pozostałe odpady niekomunalne nie więcej niż próg uproszczonej ewidencji",
        suma_inne,
        Relacja.NIE_WIEKSZE,
        r.przepis(PRZEPIS_UPROSZCZONA_INNE),
        (ODPADY_71_1_B,),
    )
    r.ustal(
        "ewidencja_wytworcy",
        "Ewidencja odpadów wytwórcy",
        ewidencja_wytworcy,
        "Ewidencję prowadzi się, gdy choćby jeden odpad nie jest zwolniony.",
        (ODPADY_66_1, ODPADY_66_4_1_A, ODPADY_66_4_4),
    )
    r.ustal(
        "ewidencja_transportu",
        "Ewidencja transportu cudzych odpadów",
        d.transport_cudzych,
        "Ewidencję transportu prowadzi się przy wożeniu cudzych odpadów.",
        (ODPADY_66_1,),
    )
    if ewidencja_wytworcy:
        uproszczona = niebezpieczne_ok and inne_ok
        r.ustal(
            "uproszczona",
            "Uproszczona ewidencja wytwórcy",
            uproszczona,
            "Uproszczona ewidencja, gdy odpady mieszczą się w progach art. 71 pkt 1.",
            (ODPADY_71_1_A, ODPADY_71_1_B),
        )
    elif d.transport_cudzych:
        # Uproszczona jest tylko dla podmiotu, który wykonuje wyłącznie usługę transportu, więc własne odpady ją wyłączają.
        r.ustal(
            "uproszczona",
            "Uproszczona ewidencja transportu",
            not odpady,
            "Uproszczona ewidencja transportu, gdy podmiot wykonuje wyłącznie usługę transportu odpadów.",
            (ODPADY_71_2,),
        )
    wpis_transport = d.transport_cudzych
    r.ustal(
        "wpis_transport",
        "Wpis do rejestru za transport cudzych odpadów",
        wpis_transport,
        "Wpis za transport cudzych odpadów, a JDG wożąca własne odpady wpisu nie ma.",
        (ODPADY_50_1_5_B,),
    )
    wpis_ewidencja = ewidencja_wytworcy and not d.pozwolenie
    r.ustal(
        "wpis_ewidencja",
        "Wpis do rejestru za ewidencję wytwórcy",
        wpis_ewidencja,
        "Wpis za ewidencję wytwórcy, gdy nie ma pozwolenia.",
        (ODPADY_50_1_5_E,),
    )
    wpis_na_wniosek = wpis_transport or wpis_ewidencja
    r.ustal(
        "wpis_na_wniosek",
        "Wpis na wniosek",
        wpis_na_wniosek,
        "Wpis składa się na wniosek.",
        (ODPADY_50_1_5_B, ODPADY_50_1_5_E),
    )
    # Pozwolenie zintegrowane albo na wytwarzanie odpadów daje wpis z urzędu bez względu na ewidencję.
    wpis_z_urzedu = d.pozwolenie
    r.ustal(
        "wpis_z_urzedu",
        "Wpis z urzędu",
        wpis_z_urzedu,
        "Przy pozwoleniu wpis jest z urzędu.",
        (ODPADY_51_1_1, ODPADY_51_1_2),
    )
    r.ustal(
        "wpis_wymagany",
        "Wpis do rejestru wymagany",
        wpis_na_wniosek or wpis_z_urzedu,
        "Wpis ma być przed rozpoczęciem działalności.",
        (ODPADY_50_2,),
    )
    if ewidencja_wytworcy:
        r.termin(PRZEPIS_SPRAWOZDANIA, r.dzien)
    return r.wynik()


def zakonczenie_bdo(r: Rachunek, d: DaneZakonczeniaBdo) -> Obliczenie:
    if d.ma_wpis:
        wykreslenie = r.termin(PRZEPIS_WYKRESLENIA, r.dzien)
        wykreslic: date | str = wykreslenie.dzien
    else:
        wykreslic = "brak wpisu"
    r.ustal(
        "wykreslic",
        "Wykreślenie z rejestru BDO",
        wykreslic,
        "Wpis wykreśla się w terminie od zaprzestania działalności.",
        (ODPADY_60_1,),
    )
    if d.sklada_sprawozdanie:
        koniec = r.termin(PRZEPIS_SPRAWOZDANIA_KONIEC, r.dzien)
        zlozyc: date | str = koniec.dzien
    else:
        zlozyc = "nie składa"
    r.ustal(
        "zlozyc_sprawozdanie",
        "Sprawozdanie za okres do zaprzestania działalności",
        zlozyc,
        "Sprawozdanie składa się w terminie po zaprzestaniu działalności.",
        (ODPADY_76_3,),
    )
    return r.wynik()


def _zwolniony(r: Rachunek, odpad: MasaOdpadu, masa: Kwota) -> bool:
    # Kod spoza tabeli zwolnienia nie jest zwolniony, więc ewidencja zaczyna się od pierwszego kilograma.
    wiersz = next((w for w in r.tabela(TABELA_ZWOLNIEN).wiersze if w.kod == odpad.kod), None)
    if wiersz is None:
        return False
    if wiersz.symbol == SYMBOL_BEZ_OGRANICZEN:
        r.ustal(
            f"zwolniony.{odpad.kod}",
            f"Zwolnienie z ewidencji kodu {odpad.kod}",
            True,
            "Ten kod nie ma limitu ilości, więc ewidencji nie ma.",
            (ODPADY_BEZ_EWIDENCJI_1,),
        )
        return True
    limit = r.wiersz_tabeli(TABELA_ZWOLNIEN, kod=odpad.kod)
    return r.porownaj(
        f"zwolniony.{odpad.kod}",
        f"Masa odpadu {odpad.kod} nie więcej niż limit zwolnienia",
        masa,
        Relacja.NIE_WIEKSZE,
        limit.kwota("limit"),
        (ODPADY_BEZ_EWIDENCJI_1, ODPADY_BEZ_EWIDENCJI_3),
    )


# Przedsiębiorcami są wspólnicy spółki cywilnej (art. 4 ust. 2 ustawy Prawo przedsiębiorców, DU/2018/646), więc obowiązki BDO dotyczą wspólnika.
OBOWIAZKI_BDO: Wybor[DaneBdo] = Wybor(
    klucz="rdzen.obowiazki_bdo",
    od=DZIEN_OBOWIAZKOW_OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(Wiersz(Gdy(), obowiazki_bdo, Okno(DZIEN_OBOWIAZKOW_OD, None)),),
)

ZAKONCZENIE_BDO: Wybor[DaneZakonczeniaBdo] = Wybor(
    klucz="rdzen.zakonczenie_bdo",
    od=DZIEN_ZAKONCZENIA_OD,
    wiersze=(Wiersz(Gdy(), zakonczenie_bdo, Okno(DZIEN_ZAKONCZENIA_OD, None)),),
)

WYBORY: tuple[Wybor[DaneBdo] | Wybor[DaneZakonczeniaBdo], ...] = (OBOWIAZKI_BDO, ZAKONCZENIE_BDO)
