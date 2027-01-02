"""Reguły darowizn CIT: odliczenie przekazanych w limicie 10 % dochodu oraz wyszczególnienie darowizn otrzymanych.

Limity i progi czyta się z `przepisy/dane/cit.toml`. Kwota limitu idzie do groszy od połowy, bo baza trzyma grosze.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane_darowizny import (
    CelDarowizny,
    DaneDarowizn,
    DaneDarowiznOtrzymanych,
    Darowizna,
    RodzajDarowizny,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_18_1A,
    CIT_18_1C,
    CIT_18_1CA,
    CIT_18_1E_1,
    CIT_18_1EB,
    CIT_18_1F_1,
    CIT_18_1F_2,
    CIT_18_1K,
    CIT_18_1_1,
    CIT_18_1_7,
    CIT_18_1_8,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KOD_RODZAJU = "cit.darowizna_rodzaj"
KOD_RZECZY = "cit.darowizna_rzecz"
KODY_ODMOW: tuple[str, ...] = (KOD_RODZAJU, KOD_RZECZY)

_KLUCZ_LIMITU = "cit.darowizny_limit"
_KLUCZ_LIMITU_LACZNEGO = "cit.darowizny_limit_laczny"
_KLUCZ_JEDNORAZOWEJ = "cit.darowizna_otrzymana_jednorazowa"
_KLUCZ_ROCZNEJ = "cit.darowizna_otrzymana_roczna"
_KLUCZ_PUBLIKACJI = "cit.darowizna_publikacja_dochod"

_PRZEPISY_CELU: dict[CelDarowizny, tuple[Podstawa, ...]] = {
    CelDarowizny.POZYTEK_PUBLICZNY: (CIT_18_1_1,),
    CelDarowizny.KULT_RELIGIJNY: (CIT_18_1_7,),
    CelDarowizny.KSZTALCENIE_ZAWODOWE: (CIT_18_1_8,),
}
_PRZEPISY_LIMITU = (CIT_18_1_1, CIT_18_1_7, CIT_18_1_8)
_NAZWY_CELU: dict[CelDarowizny, str] = {
    CelDarowizny.POZYTEK_PUBLICZNY: "pożytek publiczny",
    CelDarowizny.KULT_RELIGIJNY: "kult religijny",
    CelDarowizny.KSZTALCENIE_ZAWODOWE: "kształcenie zawodowe",
}


def sprawdz_szkole(cel: CelDarowizny, rodzaj: RodzajDarowizny | None, rzecz_kompletna: bool | None) -> None:
    """Odpowiedzi o rodzaju i stanie rzeczy przy darowiźnie dla szkoły. Zapis i reguła mają tu jedną kontrolę.

    Bez odpowiedzi to odmowa z polem, a rodzaju nie podaje się przy innych celach.
    """
    if cel is not CelDarowizny.KSZTALCENIE_ZAWODOWE:
        if rodzaj is not None:
            raise Odmowa(
                kod=KOD_RODZAJU,
                komunikat="Rodzaj darowizny podaje się tylko przy darowiźnie dla szkoły.",
                co_dalej="Zostaw pole puste.",
                pole="rodzaj_darowizny",
                przepisy=(CIT_18_1CA,),
            )
        return
    if rodzaj is None:
        raise Odmowa(
            kod=KOD_RODZAJU,
            komunikat="Przy darowiźnie dla szkoły podaj, czy to gotówka, czy rzecz.",
            co_dalej="Wybierz gotówkę albo rzecz.",
            pole="rodzaj_darowizny",
            przepisy=(CIT_18_1CA,),
        )
    if rodzaj is RodzajDarowizny.RZECZ and rzecz_kompletna is None:
        raise Odmowa(
            kod=KOD_RZECZY,
            komunikat="Przy darowiźnie rzeczowej dla szkoły podaj, czy rzecz jest kompletna, zdatna do użytku i nie starsza niż 12 lat.",
            co_dalej="Odpowiedz tak albo nie.",
            pole="rzecz_kompletna_do_12_lat",
            przepisy=(CIT_18_1CA,),
        )


def _pominiecie(dar: Darowizna) -> tuple[str, Podstawa] | None:
    """Powód wyłączenia darowizny z odliczenia i przepis, który go podaje. Brak powodu to None."""
    if not dar.udokumentowana:
        return "Darowizna nie ma dokumentu wpłaty albo oświadczenia obdarowanego.", CIT_18_1C
    if dar.obdarowany_wykluczony:
        return "Obdarowany jest wyłączony z odliczenia.", CIT_18_1A
    # Art. 18 ust. 1k dotyczy tylko darowizn z ust. 1 pkt 1, czyli na pożytek publiczny.
    if dar.cel is CelDarowizny.POZYTEK_PUBLICZNY and dar.zaliczona_do_kosztow:
        return "Darowizna na pożytek publiczny jest zaliczona do kosztów uzyskania przychodów.", CIT_18_1K
    # Art. 18 ust. 1ca: odliczenie dla szkoły tylko za materiały dydaktyczne lub środki trwałe, kompletne i nie starsze niż 12 lat.
    if dar.cel is CelDarowizny.KSZTALCENIE_ZAWODOWE:
        if dar.rodzaj is RodzajDarowizny.GOTOWKA:
            return "Darowizna pieniężna dla szkoły nie jest materiałem dydaktycznym ani środkiem trwałym.", CIT_18_1CA
        if dar.rodzaj is RodzajDarowizny.RZECZ and dar.rzecz_kompletna_do_12_lat is False:
            return "Rzecz przekazana szkole jest niekompletna, niezdatna do użytku albo starsza niż 12 lat.", CIT_18_1CA
    return None


def _limit(
    r: Rachunek,
    klucz: str,
    nazwa: str,
    klucz_procentu: str,
    dochod: Decimal,
    dochod_kwota: Kwota,
    przepisy: tuple[Podstawa, ...],
) -> Kwota:
    # Przy stracie albo zerowym dochodzie nie ma od czego liczyć limitu, więc limit wynosi zero.
    if dochod <= 0:
        return r.zero(klucz, nazwa, "Dochód łączny nie jest dodatni, więc limit wynosi zero.", przepisy)
    procent = r.przepis(klucz_procentu, jako=f"{klucz}.procent")
    surowy = r.iloczyn(f"{klucz}.surowy", "Procent dochodu przed zaokrągleniem", dochod_kwota, procent, przepisy=przepisy)
    return r.zaokraglij(klucz, nazwa, surowy, Zaokraglenie.GROSZ_OD_POLOWY, przepisy)


def darowizny(r: Rachunek, d: DaneDarowizn) -> Obliczenie:
    """Odliczenie darowizn przekazanych. Cele w kolejności Enuma, każdy najwyżej do limitu celu i pozostałego limitu łącznego."""
    dochod = r.dana("dochod_laczny", "Dochód łączny", d.dochod_laczny, Jednostka.ZL)
    limit_celu = _limit(
        r, "limit_celu", "Limit darowizn jednego celu", _KLUCZ_LIMITU, d.dochod_laczny, dochod, _PRZEPISY_LIMITU
    )
    limit_laczny = _limit(
        r, "limit_laczny", "Limit łączny darowizn", _KLUCZ_LIMITU_LACZNEGO, d.dochod_laczny, dochod, (CIT_18_1A,)
    )
    liczone: dict[CelDarowizny, list[Kwota]] = {cel: [] for cel in CelDarowizny}
    for n, dar in enumerate(d.darowizny):
        sprawdz_szkole(dar.cel, dar.rodzaj, dar.rzecz_kompletna_do_12_lat)
        pominiecie = _pominiecie(dar)
        if pominiecie is not None:
            powod, przepis = pominiecie
            r.ustal(f"pominieta.{n}", "Darowizna pominięta", powod, "Ustawa wyłącza ją z odliczenia.", (przepis,))
            continue
        liczone[dar.cel].append(r.dana(f"darowizna.{n}", "Darowizna przekazana", dar.kwota, Jednostka.ZL))

    pozostalo = limit_laczny
    odliczone: list[Kwota] = []
    for cel in CelDarowizny:
        nazwa = _NAZWY_CELU[cel]
        suma = r.suma(f"suma.{cel.name}", f"Darowizny: {nazwa}", *liczone[cel], przepisy=_PRZEPISY_CELU[cel])
        przyznana = r.mniejsza(
            f"darowizny.{cel.name}",
            f"Odliczenie darowizn: {nazwa}",
            suma,
            limit_celu,
            pozostalo,
            przepisy=(*_PRZEPISY_CELU[cel], CIT_18_1A),
        )
        pozostalo = r.roznica(f"pozostalo.{cel.name}", "Pozostały limit łączny", pozostalo, przyznana, przepisy=(CIT_18_1A,))
        odliczone.append(przyznana)
    razem = r.suma("odliczenie_darowizn", "Odliczenie darowizn", *odliczone, przepisy=_PRZEPISY_LIMITU)
    return r.wynik(*odliczone, razem)


def darowizny_otrzymane(r: Rachunek, d: DaneDarowiznOtrzymanych) -> Obliczenie:
    """Suma darowizn otrzymanych, wyszczególnienie darczyńców będących osobami prawnymi i publikacja przy dochodzie.

    Wyszczególnienie dotyczy spółki będącej organizacją pożytku publicznego. Program tego nie sprawdza, bo nie ma tej cechy w danych firmy.
    """
    kwoty = [r.dana(f"otrzymana.{n}", "Darowizna otrzymana", dar.kwota, Jednostka.ZL) for n, dar in enumerate(d.darowizny)]
    razem = r.suma("razem", "Darowizny otrzymane w roku", *kwoty, przepisy=(CIT_18_1E_1,))

    dochod = r.dana("dochod", "Dochód", d.dochod, Jednostka.ZL)
    prog_publikacji = r.przepis(_KLUCZ_PUBLIKACJI, jako="publikacja.prog")
    dochod_powyzej = r.porownaj(
        "publikacja.dochod", "Dochód większy niż próg publikacji", dochod, Relacja.WIEKSZE, prog_publikacji,
        przepisy=(CIT_18_1EB, CIT_18_1F_2),
    )
    # Obowiązek publikacji dotyczy podatnika, który darowizny otrzymał, więc bez darowizn publikacji nie ma.
    r.ustal(
        "publikacja", "Publikacja informacji o darowiznach", dochod_powyzej and bool(kwoty),
        "Dochód przekracza próg, a spółka otrzymała darowizny.", (CIT_18_1EB, CIT_18_1F_2),
    )

    grupy: dict[str, list[int]] = {}
    for n, dar in enumerate(d.darowizny):
        if dar.osoba_prawna:
            grupy.setdefault(dar.darczynca, []).append(n)
    prog_jednorazowej = r.przepis(_KLUCZ_JEDNORAZOWEJ, jako="wyszczegolnienie.jednorazowa")
    prog_rocznej = r.przepis(_KLUCZ_ROCZNEJ, jako="wyszczegolnienie.roczna")
    przepisy = (CIT_18_1E_1, CIT_18_1F_1)
    for j, (darczynca, indeksy) in enumerate(grupy.items()):
        lista = [kwoty[n] for n in indeksy]
        najwieksza = r.wieksza(f"najwieksza.{j}", "Największa darowizna darczyńcy", *lista)
        suma = r.suma(f"suma.{j}", "Suma darowizn darczyńcy w roku", *lista, przepisy=przepisy)
        jednorazowa = r.porownaj(
            f"jednorazowa.{j}", "Jedna darowizna większa niż próg", najwieksza, Relacja.WIEKSZE, prog_jednorazowej,
            przepisy=przepisy,
        )
        roczna = r.porownaj(
            f"roczna.{j}", "Suma darowizn większa niż próg roczny", suma, Relacja.WIEKSZE, prog_rocznej,
            przepisy=przepisy,
        )
        if jednorazowa or roczna:
            r.ustal(
                f"darczynca.{j}", "Darczyńca do wyszczególnienia", darczynca,
                "Osoba prawna przekroczyła próg, więc podaje się jej nazwę i adres.", przepisy,
            )
    return r.wynik(razem)


_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)

# `od` tabeli musi być dniem początku okien BRAK_*, inaczej tabela ma dziurę przed nimi i nie wczyta się.
WYBOR_DAROWIZN: Wybor[DaneDarowizn] = Wybor(
    klucz="cit.darowizny_roku",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=darowizny, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_DAROWIZN_OTRZYMANYCH: Wybor[DaneDarowiznOtrzymanych] = Wybor(
    klucz="cit.darowizny_otrzymane_roku",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=darowizny_otrzymane, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneDarowizn] | Wybor[DaneDarowiznOtrzymanych], ...] = (
    WYBOR_DAROWIZN,
    WYBOR_DAROWIZN_OTRZYMANYCH,
)
