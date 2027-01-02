"""Korekta roczna VAT (art. 91 ust. 1 do 3) i korekta przy sprzedaży środka trwałego (art. 91 ust. 4 do 6).

Reguły liczą z danych i niczego nie zapisują. Dane z ewidencji czyta usługa.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_korekta_roczna import DaneKorektyRocznej, DaneSprzedazySrodka, SrodekKorekty
from eliczydlo.moduly.vat.dane_okres import RodzajOkresu
from eliczydlo.moduly.vat.dane_proporcja import RodzajProporcji
from eliczydlo.moduly.vat.podstawy import VAT_91_1A, VAT_91_1B, VAT_91_2, VAT_91_3, VAT_91_4, VAT_91_5, VAT_91_7A
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Pierwsza wersja danych korekty VAT (DU/2025/775, od 16.05.2025). Zgodnie z C-10 ta sama reguła liczy rok 2025.
OD_KOREKTY = date(2025, 5, 16)
# Korekta dotyczy firmy i wspólnika (W-WSZYSCY): obowiązek trwa po utracie statusu, art. 99 ust. 7 pkt 2.
DOTYCZY = (Podmiot.FIRMA, Podmiot.WSPOLNIK)

KODY_ODMOW: tuple[str, ...] = ("vat.rezygnacja_niedozwolona", "vat.sprzedaz_srodka_nieznana")


def _rezygnacja_niedozwolona() -> Odmowa:
    return Odmowa(
        kod="vat.rezygnacja_niedozwolona",
        komunikat="Z tej korekty nie wolno zrezygnować.",
        co_dalej="Zapisz korektę roczną.",
        pole="rezygnacja",
        przepisy=(VAT_91_1A, VAT_91_1B),
    )


def _sprzedaz_nieznana() -> Odmowa:
    return Odmowa(
        kod="vat.sprzedaz_srodka_nieznana",
        komunikat="Nie wiadomo, czy sprzedaż środka była opodatkowana.",
        co_dalej="Zaznacz tak albo nie.",
        pole="opodatkowana",
        przepisy=(VAT_91_4,),
    )


# Składnik korekty rocznej: klucz, kwota przed rezygnacją, różnica proporcji i czy to środek drogi (powyżej progu).
type _Skladnik = tuple[str, Kwota, Kwota, bool]


def _srodek(
    r: Rachunek, d: DaneKorektyRocznej, s: SrodekKorekty, roku: Kwota, prog: Kwota, lata: Kwota
) -> tuple[Kwota, Kwota, bool]:
    # Zwraca kwotę środka, różnicę proporcji od nabycia i czy środek jest drogi (powyżej progu, rozkładany na lata).
    wartosc = r.dana(f"wartosc.{s.id}", f"Wartość początkowa środka {s.id}", s.wartosc_poczatkowa, Jednostka.ZL)
    podatek = r.dana(f"podatek.{s.id}", f"Podatek od środka {s.id}", s.podatek, Jednostka.ZL)
    nabycie = r.dana(
        f"proporcja_nabycia.{s.id}", f"Proporcja przy nabyciu środka {s.id}", s.proporcja_przy_nabyciu, Jednostka.ULAMEK
    )
    roznica = r.roznica(
        f"roznica_nabycia.{s.id}", f"Zmiana proporcji od nabycia, środek {s.id}", roku, nabycie, przepisy=(VAT_91_2,)
    )
    tani = r.porownaj(
        f"tani.{s.id}",
        f"Wartość środka nie więcej niż próg, środek {s.id}",
        wartosc,
        Relacja.NIE_WIEKSZE,
        prog,
        (VAT_91_7A,),
    )
    if tani:
        # Środek do progu odlicza się jednorazowo, cały podatek, tylko w roku oddania.
        if d.rok == s.rok_oddania:
            kwota = r.iloczyn(f"srodek.{s.id}", f"Korekta środka {s.id}", podatek, roznica, przepisy=(VAT_91_2,))
        else:
            kwota = r.zero(
                f"srodek.{s.id}",
                f"Korekta środka {s.id}",
                "Środek do progu ma korektę tylko w roku oddania.",
                (VAT_91_2,),
                (podatek,),
            )
        return kwota, roznica, False
    # Droższy środek: podatek rozkłada się na lata z przepisu, od roku oddania włącznie.
    w_okresie = s.rok_oddania <= d.rok <= s.rok_oddania + int(lata.wartosc) - 1
    r.ustal(
        f"w_okresie.{s.id}",
        f"Rok w okresie korekty, środek {s.id}",
        w_okresie,
        "Korekta trwa przez lata z przepisu, od roku oddania włącznie.",
        (VAT_91_2,),
    )
    if not w_okresie:
        kwota = r.zero(f"srodek.{s.id}", f"Korekta środka {s.id}", "Rok poza okresem korekty.", (VAT_91_2,), (podatek,))
    else:
        rata = r.iloraz(f"rata.{s.id}", f"Rata z podatku środka {s.id}", podatek, lata, przepisy=(VAT_91_2,))
        kwota = r.iloczyn(f"srodek.{s.id}", f"Korekta środka {s.id}", rata, roznica, przepisy=(VAT_91_2,))
    return kwota, roznica, True


def _rezygnacja(r: Rachunek, skladniki: tuple[_Skladnik, ...], roku: Kwota, wstepna: Kwota) -> dict[str, Kwota]:
    # Rezygnacja (art. 91 ust. 1a i 1b): składnik mieszczący się w granicy daje zero, reszta liczy się normalnie.
    prog_roznicy = r.przepis("vat.korekta_roczna_roznica")
    prog_kwoty = r.przepis("vat.korekta_roczna_kwota")
    wynik: dict[str, Kwota] = {}
    mieszczy_sie = False
    for klucz, kwota, roznica, _drogi in skladniki:
        bez_znaku = r.dana(
            f"bez_znaku.{klucz}", f"Różnica proporcji bez znaku, {klucz}", abs(roznica.wartosc), Jednostka.ULAMEK
        )
        pomin = r.porownaj(
            f"pominieto.{klucz}",
            f"Składnik objęty rezygnacją, {klucz}",
            bez_znaku,
            Relacja.NIE_WIEKSZE,
            prog_roznicy,
            (VAT_91_1B,),
        )
        if pomin:
            mieszczy_sie = True
            wynik[klucz] = r.zero(
                f"zerowa.{klucz}",
                f"Korekta bez składnika {klucz}",
                "Składnik mieści się w granicy rezygnacji.",
                (VAT_91_1B,),
                (kwota,),
            )
        else:
            wynik[klucz] = kwota
    if not mieszczy_sie:
        raise _rezygnacja_niedozwolona()
    if r.porownaj(
        "roku_nizsza", "Proporcja roku niższa od wstępnej", roku, Relacja.MNIEJSZE, wstepna, (VAT_91_1B,)
    ):
        # Gdy proporcja spada, suma ujemnych składników (pozostałe i drogie środki, przed rezygnacją) nie może przekroczyć progu.
        ujemne = sum(
            (
                kwota.wartosc
                for klucz, kwota, _roznica, drogi in skladniki
                if (klucz == "pozostale" or drogi) and kwota.wartosc < 0
            ),
            Decimal(0),
        )
        suma = r.dana("ujemne_bez_znaku", "Suma ujemnych kwot bez znaku", abs(ujemne), Jednostka.ZL)
        if not r.porownaj(
            "ujemne_ponizej_progu",
            "Suma ujemnych kwot nie przekracza progu",
            suma,
            Relacja.NIE_WIEKSZE,
            prog_kwoty,
            (VAT_91_1B,),
        ):
            raise _rezygnacja_niedozwolona()
    return wynik


def _okres_ujecia(d: DaneKorektyRocznej) -> str:
    # Napis RRRR-MM pierwszego miesiąca okresu, w którym korekta się ujmuje.
    koniec = d.koniec_dzialalnosci
    if koniec is None:
        return f"{d.rok + 1:04d}-01"
    # Art. 91 ust. 3: przy zakończeniu działalności korekta idzie do ostatniego okresu rozliczeniowego.
    if d.rodzaj_okresu is RodzajOkresu.KWARTAL:
        pierwszy = ((koniec.month - 1) // 3) * 3 + 1
        return f"{koniec.year:04d}-{pierwszy:02d}"
    return f"{koniec.year:04d}-{koniec.month:02d}"


def korekta_roczna(r: Rachunek, d: DaneKorektyRocznej) -> Obliczenie:
    # Rezygnacja dotyczy tylko sprzedaży: art. 90c ust. 1 odsyła do art. 91 ust. 2 do 9, a rezygnacja stoi w ust. 1a i 1b.
    if d.rezygnacja and d.rodzaj is RodzajProporcji.DZIALALNOSC:
        raise _rezygnacja_niedozwolona()
    roku = r.dana("proporcja_roku", "Proporcja roku", d.proporcja_roku, Jednostka.ULAMEK)
    wstepna = r.dana("proporcja_wstepna", "Proporcja wstępna", d.proporcja_wstepna, Jednostka.ULAMEK)
    podatek = r.dana("podatek_mieszany", "Podatek od zakupów mieszanych roku", d.podatek_mieszany, Jednostka.ZL)
    roznica = r.roznica(
        "roznica_pozostale", "Zmiana proporcji roku wobec wstępnej", roku, wstepna, przepisy=(VAT_91_2,)
    )
    biezaca = r.iloczyn(
        "pozostale", "Korekta pozostałych zakupów przed zaokrągleniem", podatek, roznica, przepisy=(VAT_91_2,)
    )
    prog = r.przepis("vat.korekta_prog_srodka")
    lata_ruchomosci = r.przepis("vat.korekta_lata_ruchomosci")
    lata_nieruchomosci = r.przepis("vat.korekta_lata_nieruchomosci")
    skladniki: list[_Skladnik] = [("pozostale", biezaca, roznica, True)]
    for s in d.srodki:
        lata = lata_nieruchomosci if s.nieruchomosc else lata_ruchomosci
        kwota, roznica_srodka, drogi = _srodek(r, d, s, roku, prog, lata)
        skladniki.append((f"srodek.{s.id}", kwota, roznica_srodka, drogi))
    if d.rezygnacja:
        finalne = _rezygnacja(r, tuple(skladniki), roku, wstepna)
    else:
        finalne = {klucz: kwota for klucz, kwota, _roznica, _drogi in skladniki}
    srodki_przed = r.suma(
        "korekta_srodki_przed_zaokragleniem",
        "Korekta środków trwałych przed zaokrągleniem",
        *(kwota for klucz, kwota in finalne.items() if klucz != "pozostale"),
        przepisy=(VAT_91_2,),
    )
    korekta_pozostale = r.zaokraglij(
        "korekta_pozostale",
        "Korekta pozostałych zakupów (K_45)",
        finalne["pozostale"],
        Zaokraglenie.GROSZ_OD_POLOWY,
        (),
    )
    korekta_srodki = r.zaokraglij(
        "korekta_srodki", "Korekta środków trwałych (K_44)", srodki_przed, Zaokraglenie.GROSZ_OD_POLOWY, ()
    )
    r.ustal(
        "okres_ujecia",
        "Okres ujęcia",
        _okres_ujecia(d),
        "Styczeń następnego roku, a przy zakończeniu działalności ostatni okres przed końcem.",
        (VAT_91_3,) if d.koniec_dzialalnosci is not None else (VAT_91_2,),
    )
    return r.wynik(korekta_pozostale, korekta_srodki)


def sprzedaz_srodka(r: Rachunek, d: DaneSprzedazySrodka) -> Obliczenie:
    s = d.srodek
    if d.opodatkowana is None:
        raise _sprzedaz_nieznana()
    prog = r.przepis("vat.korekta_prog_srodka")
    wartosc = r.dana("wartosc", "Wartość początkowa środka", s.wartosc_poczatkowa, Jednostka.ZL)
    if r.porownaj("tani", "Wartość środka nie więcej niż próg", wartosc, Relacja.NIE_WIEKSZE, prog, (VAT_91_7A,)):
        return r.wynik(
            r.zero(
                "korekta_sprzedaz",
                "Korekta przy sprzedaży",
                "Środek do progu nie ma korekty przy sprzedaży.",
                (VAT_91_7A,),
                (wartosc, prog),
            )
        )
    klucz_lat = "vat.korekta_lata_nieruchomosci" if s.nieruchomosc else "vat.korekta_lata_ruchomosci"
    lata = r.przepis(klucz_lat)
    koniec_okresu = s.rok_oddania + int(lata.wartosc) - 1
    if d.dzien_sprzedazy.year > koniec_okresu:
        return r.wynik(
            r.zero("korekta_sprzedaz", "Korekta przy sprzedaży", "Sprzedaż po okresie korekty.", (VAT_91_4,), (wartosc,))
        )
    pozostale = r.dana(
        "pozostale_lata",
        "Pozostałe lata korekty, razem z rokiem sprzedaży",
        Decimal(koniec_okresu - d.dzien_sprzedazy.year + 1),
        Jednostka.LATA,
    )
    podatek = r.dana("podatek", "Podatek od środka", s.podatek, Jednostka.ZL)
    cel = r.dana("cel", "Cel: sprzedaż opodatkowana", Decimal(1 if d.opodatkowana else 0), Jednostka.ULAMEK)
    nabycie = r.dana("proporcja_nabycia", "Proporcja przy nabyciu", s.proporcja_przy_nabyciu, Jednostka.ULAMEK)
    roznica = r.roznica("roznica", "Cel minus proporcja przy nabyciu", cel, nabycie, przepisy=(VAT_91_5,))
    rata = r.iloraz("rata", "Rata z podatku", podatek, lata, przepisy=(VAT_91_5,))
    surowa = r.iloczyn("korekta_surowa", "Korekta przed zaokrągleniem", rata, pozostale, roznica, przepisy=(VAT_91_5,))
    korekta = r.zaokraglij("korekta_sprzedaz", "Korekta przy sprzedaży", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ())
    return r.wynik(korekta)


WYBOR_KOREKTA_ROCZNA = Wybor(
    klucz="vat.korekta_roczna",
    od=OD_KOREKTY,
    wiersze=(Wiersz(gdy=Gdy(), regula=korekta_roczna, okno=Okno(OD_KOREKTY, None)),),
    dotyczy=DOTYCZY,
)

WYBOR_SPRZEDAZ_SRODKA = Wybor(
    klucz="vat.korekta_sprzedaz_srodka",
    od=OD_KOREKTY,
    wiersze=(Wiersz(gdy=Gdy(), regula=sprzedaz_srodka, okno=Okno(OD_KOREKTY, None)),),
    dotyczy=DOTYCZY,
)

WYBORY: tuple[Wybor[DaneKorektyRocznej] | Wybor[DaneSprzedazySrodka], ...] = (
    WYBOR_KOREKTA_ROCZNA,
    WYBOR_SPRZEDAZ_SRODKA,
)
