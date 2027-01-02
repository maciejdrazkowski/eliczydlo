"""Reguła dekretu: treść zapisu, znaki kwot, daty, rodzaj dowodu, bilans, przeliczenie waluty i ujęcie na bieżąco."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_dekret import (
    DaneDekretu,
    KursDekretu,
    PozycjaDekretu,
    RodzajDowodu,
    Strona,
    ZapiszDekret,
)
from eliczydlo.moduly.ksiegi.podstawy import (
    BIEZACO,
    BIEZACO_PKT_1,
    BIEZACO_PKT_2,
    CHRONOLOGIA,
    DEKRETACJA,
    KORYGUJACE,
    KURS,
    PODWOJNY,
    TRESC,
    W_WALUCIE,
    ZASTEPCZE,
    ZBIORCZE,
    ZDARZENIE,
    ZNAKI,
)
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

_GROSZ = Decimal("0.01")

# Dekret zaczyna się od stanu prawnego 2.11.2022, od którego akty.toml ma tekst ustawy o rachunkowości z cytowanymi przepisami.
OD = date(2022, 11, 2)

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.dekret_niepelny",
    "ksiegi.zla_kwota",
    "ksiegi.mieszane_znaki",
    "ksiegi.ujecie_przed_operacja",
    "ksiegi.zly_rok_ujecia",
    "ksiegi.zly_miesiac_ujecia",
    "ksiegi.dowod_zbiorczy",
    "ksiegi.dowod_zastepczy",
    "ksiegi.dowod_zastepczy_pytanie",
    "ksiegi.dowod_zastepczy_zakazany",
    "ksiegi.korekta_pola",
    "ksiegi.dekret_niezbilansowany",
    "ksiegi.brak_kursu",
    "ksiegi.zle_przeliczenie",
)


def sprawdz_dekret(r: Rachunek, d: DaneDekretu) -> Obliczenie:
    p = d.polecenie
    _sprawdz_tresc(p)
    kwoty = tuple(
        r.dana(f"pozycja.{i}", f"Kwota pozycji {i + 1}", pozycja.kwota, Jednostka.ZL)
        for i, pozycja in enumerate(p.pozycje)
    )
    _sprawdz_znaki(r, kwoty)
    _sprawdz_ujecie_po_operacji(r, p)
    _sprawdz_rok(d)
    _sprawdz_miesiac(d)
    _sprawdz_rodzaj_dowodu(p)
    suma_wn, suma_ma = _sprawdz_bilans(r, p.pozycje, kwoty)
    _sprawdz_walute(r, d, kwoty)
    _ujecie_na_biezaco(r, d)
    miesiac = f"{p.data_ujecia.year:04d}-{p.data_ujecia.month:02d}"
    r.ustal("miesiac_ujecia", "Miesiąc ujęcia", miesiac, f"Dekret wchodzi do miesiąca {miesiac}.", (DEKRETACJA,))
    return r.wynik(suma_wn, suma_ma)


def _sprawdz_tresc(p: ZapiszDekret) -> None:
    # Bez opisu, numeru dowodu i osoby dowodu nie da się skontrolować, więc brak któregokolwiek to odmowa przed kwotami.
    for pole, tekst in (
        ("opis", p.opis),
        ("numer_dowodu", p.numer_dowodu),
        ("osoba_odpowiedzialna", p.osoba_odpowiedzialna),
    ):
        if not _niepusty(tekst):
            raise _niepelny(pole)
    if len(p.pozycje) < 2:
        raise _niepelny("pozycje")
    for i, pozycja in enumerate(p.pozycje):
        # Kwota w walucie bez waluty albo waluta bez kwoty nie mówi, co przeliczać, więc brak jednego z pól to odmowa.
        if pozycja.kwota_waluty is not None and pozycja.waluta is None:
            raise _niepelny(f"pozycje.{i}.waluta")
        if pozycja.waluta is not None and pozycja.kwota_waluty is None:
            raise _niepelny(f"pozycje.{i}.kwota_waluty")
        if not _kwota_poprawna(pozycja.kwota):
            raise _zla_kwota(f"pozycje.{i}.kwota")
        if pozycja.kwota_waluty is not None and not _kwota_poprawna(pozycja.kwota_waluty):
            raise _zla_kwota(f"pozycje.{i}.kwota_waluty")


def _sprawdz_znaki(r: Rachunek, kwoty: tuple[Kwota, ...]) -> None:
    # Dekret ma jeden znak kwot, więc storno zapisuje się w całości z minusem, a nie razem z dodatnimi pozycjami.
    zero = r.dana("zero", "Zero", Decimal("0"), Jednostka.ZL)
    najmniejsza = r.mniejsza("najmniejsza", "Najmniejsza kwota pozycji", *kwoty, przepisy=(ZNAKI,))
    najwieksza = r.wieksza("najwieksza", "Największa kwota pozycji", *kwoty, przepisy=(ZNAKI,))
    ujemna = r.porownaj("ujemna", "Najmniejsza kwota poniżej zera", najmniejsza, Relacja.MNIEJSZE, zero, (ZNAKI,))
    dodatnia = r.porownaj("dodatnia", "Największa kwota powyżej zera", najwieksza, Relacja.WIEKSZE, zero, (ZNAKI,))
    if ujemna and dodatnia:
        raise Odmowa(
            kod="ksiegi.mieszane_znaki",
            komunikat="Zapis ma jednocześnie kwoty dodatnie i ujemne.",
            co_dalej="Podziel go na dwa dekrety albo przenieś kwotę na drugą stronę.",
            pole="pozycje",
            przepisy=(ZNAKI,),
        )


def _sprawdz_ujecie_po_operacji(r: Rachunek, p: ZapiszDekret) -> None:
    if not r.porownaj_dni(
        "ujecie_po_operacji",
        "Ujęcie nie wcześniej niż operacja",
        p.data_ujecia,
        Relacja.NIE_MNIEJSZE,
        p.data_operacji,
        (CHRONOLOGIA,),
    ):
        raise Odmowa(
            kod="ksiegi.ujecie_przed_operacja",
            komunikat="Dzień ujęcia jest wcześniejszy niż dzień operacji.",
            co_dalej=f"Podaj dzień ujęcia nie wcześniejszy niż {_data(p.data_operacji)}.",
            pole="data_ujecia",
            przepisy=(CHRONOLOGIA,),
        )


def _sprawdz_rok(d: DaneDekretu) -> None:
    # Operacja z roku, który jest jeszcze otwarty, należy do tego roku.
    # Rok zamknięty albo sprzed programu idzie do bieżącego.
    if d.rok_operacji_otwarty and not _w_okresie(d):
        raise Odmowa(
            kod="ksiegi.zly_rok_ujecia",
            komunikat=f"Operacja z {_data(d.polecenie.data_operacji)} należy do roku, który jest jeszcze otwarty.",
            co_dalej="Podaj dzień ujęcia w tamtym roku obrotowym.",
            pole="data_ujecia",
            przepisy=(ZDARZENIE,),
        )


def _sprawdz_miesiac(d: DaneDekretu) -> None:
    p = d.polecenie
    # Zdarzenie wchodzi do okresu, w którym nastąpiło. Korekta jest wyjątkiem, bo poprawia błąd we własnym miesiącu.
    if p.rodzaj_dowodu is RodzajDowodu.KORYGUJACY or not _w_okresie(d):
        return
    if _miesiac(p.data_operacji) != _miesiac(p.data_ujecia):
        raise Odmowa(
            kod="ksiegi.zly_miesiac_ujecia",
            komunikat=f"Operacja z {_data(p.data_operacji)} należy do innego miesiąca.",
            co_dalej="Podaj dzień ujęcia w miesiącu operacji.",
            pole="data_ujecia",
            przepisy=(ZDARZENIE,),
        )


def _sprawdz_rodzaj_dowodu(p: ZapiszDekret) -> None:
    # Każde pole dowodu należy do jednego rodzaju, więc poza tym rodzajem musi być puste.
    zbiorczy = p.rodzaj_dowodu is RodzajDowodu.ZBIORCZY
    if zbiorczy != bool(p.dowody_zrodlowe):
        raise Odmowa(
            kod="ksiegi.dowod_zbiorczy",
            komunikat="Dowód zbiorczy wymienia pojedynczo dowody źródłowe, a inne dowody ich nie mają.",
            co_dalej="Wpisz numery dowodów albo zmień rodzaj dowodu.",
            pole="dowody_zrodlowe",
            przepisy=(ZBIORCZE,),
        )
    zastepczy = p.rodzaj_dowodu is RodzajDowodu.ZASTEPCZY
    if zastepczy != _niepusty(p.uzasadnienie_braku):
        raise Odmowa(
            kod="ksiegi.dowod_zastepczy",
            komunikat="Dowód zastępczy wymaga uzasadnienia, a inne dowody go nie mają.",
            co_dalej="Napisz, dlaczego nie ma dowodu od kontrahenta, albo zmień rodzaj dowodu.",
            pole="uzasadnienie_braku",
            przepisy=(ZASTEPCZE,),
        )
    if zastepczy:
        _sprawdz_zakup_zastepczy(p.zakup_vat_lub_metale)
    elif p.zakup_vat_lub_metale is not None:
        # Pytanie o zakup zadaje się tylko przy dowodzie zastępczym, więc odpowiedź przy innym dowodzie to błąd.
        raise Odmowa(
            kod="ksiegi.dowod_zastepczy",
            komunikat="Odpowiedź o zakup VAT albo skup metali dotyczy tylko dowodu zastępczego.",
            co_dalej="Usuń odpowiedź albo zmień rodzaj dowodu na zastępczy.",
            pole="zakup_vat_lub_metale",
            przepisy=(ZASTEPCZE,),
        )
    korygujacy = p.rodzaj_dowodu is RodzajDowodu.KORYGUJACY
    if korygujacy:
        poprawna = p.koryguje_id is not None and _niepusty(p.powod_korekty)
    else:
        poprawna = p.koryguje_id is None and not _niepusty(p.powod_korekty)
    if not poprawna:
        raise Odmowa(
            kod="ksiegi.korekta_pola",
            komunikat="Dowód korygujący wskazuje poprawiany dekret i powód, a inne dowody ich nie mają.",
            co_dalej="Wskaż dekret i powód albo zmień rodzaj dowodu.",
            pole="koryguje_id",
            przepisy=(KORYGUJACE,),
        )


def _sprawdz_zakup_zastepczy(zakup: bool | None) -> None:
    if zakup is None:
        raise Odmowa(
            kod="ksiegi.dowod_zastepczy_pytanie",
            komunikat="Nie wiadomo, czy operacja to zakup opodatkowany VAT albo skup metali nieżelaznych od ludności.",
            co_dalej="Odpowiedz na to pytanie.",
            pole="zakup_vat_lub_metale",
            przepisy=(ZASTEPCZE,),
        )
    if zakup:
        raise Odmowa(
            kod="ksiegi.dowod_zastepczy_zakazany",
            komunikat="Tej operacji nie wolno udokumentować dowodem zastępczym.",
            co_dalej="Zdobądź fakturę albo inny dowód od kontrahenta.",
            pole="rodzaj_dowodu",
            przepisy=(ZASTEPCZE,),
        )


def _sprawdz_bilans(
    r: Rachunek, pozycje: tuple[PozycjaDekretu, ...], kwoty: tuple[Kwota, ...]
) -> tuple[Kwota, Kwota]:
    wn = tuple(kwota for pozycja, kwota in zip(pozycje, kwoty, strict=True) if pozycja.strona is Strona.WN)
    ma = tuple(kwota for pozycja, kwota in zip(pozycje, kwoty, strict=True) if pozycja.strona is Strona.MA)
    suma_wn = r.suma("suma_wn", "Suma po stronie Wn", *wn)
    suma_ma = r.suma("suma_ma", "Suma po stronie Ma", *ma)
    if not r.porownaj("bilans", "Strony Wn i Ma są równe", suma_wn, Relacja.ROWNE, suma_ma, (PODWOJNY,)):
        raise Odmowa(
            kod="ksiegi.dekret_niezbilansowany",
            komunikat=f"Strona Wn ma {kwota_tekst(suma_wn.wartosc)}, a strona Ma {kwota_tekst(suma_ma.wartosc)}.",
            co_dalej="Popraw kwoty, żeby obie strony były równe.",
            pole="pozycje",
            przepisy=(PODWOJNY,),
        )
    return suma_wn, suma_ma


def _sprawdz_walute(r: Rachunek, d: DaneDekretu, kwoty: tuple[Kwota, ...]) -> None:
    przeliczane: list[tuple[int, Decimal]] = []
    for i, pozycja in enumerate(d.polecenie.pozycje):
        if pozycja.kwota_waluty is not None:
            przeliczane.append((i, pozycja.kwota_waluty))
    if not przeliczane:
        return
    kurs = _kurs_pozycji(d.polecenie)
    kurs_kwota = r.dana("kurs", "Kurs waluty w złotych", kurs.kurs, Jednostka.ZL_ZA_WALUTE)
    tolerancja = r.dana("tolerancja", "Dopuszczalna różnica przeliczenia", d.tolerancja, Jednostka.ZL)
    for i, kwota_waluty in przeliczane:
        _sprawdz_przeliczenie(r, i, kwota_waluty, kwoty[i], kurs_kwota, tolerancja)


def _kurs_pozycji(p: ZapiszDekret) -> KursDekretu:
    kurs = p.kurs
    if kurs is None:
        raise _brak_kursu()
    if any(pozycja.kwota_waluty is not None and pozycja.waluta != kurs.waluta for pozycja in p.pozycje):
        raise _brak_kursu()
    return kurs


def _sprawdz_przeliczenie(
    r: Rachunek, i: int, kwota_waluty: Decimal, kwota: Kwota, kurs: Kwota, tolerancja: Kwota
) -> None:
    w_walucie = r.dana(f"kwota_waluty.{i}", f"Kwota w walucie, pozycja {i + 1}", kwota_waluty, Jednostka.WALUTA)
    przeliczona = r.przelicz(
        f"przeliczona.{i}", f"Kwota w złotych po kursie, pozycja {i + 1}", w_walucie, kurs, (W_WALUCIE,),
    )
    # Kwota na dekrecie ma grosze, więc przeliczenie zaokrąglamy do grosza tak samo jak przy wpisie.
    zaokraglona = r.zaokraglij(
        f"zaokraglona.{i}", f"Kwota po zaokrągleniu do grosza, pozycja {i + 1}",
        przeliczona, Zaokraglenie.GROSZ_OD_POLOWY, (W_WALUCIE,),
    )
    wieksza = r.wieksza(f"wieksza.{i}", f"Większa z kwot, pozycja {i + 1}", zaokraglona, kwota)
    mniejsza = r.mniejsza(f"mniejsza.{i}", f"Mniejsza z kwot, pozycja {i + 1}", zaokraglona, kwota)
    roznica = r.roznica(
        f"roznica_kursu.{i}", f"Różnica przeliczenia, pozycja {i + 1}", wieksza, mniejsza, przepisy=(KURS,),
    )
    if r.porownaj(
        f"roznica_ponad_tolerancje.{i}",
        f"Różnica ponad tolerancję, pozycja {i + 1}",
        roznica,
        Relacja.WIEKSZE,
        tolerancja,
        (KURS,),
    ):
        raise Odmowa(
            kod="ksiegi.zle_przeliczenie",
            komunikat="Kwota w złotych nie wynika z kwoty w walucie i kursu.",
            co_dalej="Popraw kwotę albo kurs.",
            pole=f"pozycje.{i}.kwota",
            przepisy=(W_WALUCIE, KURS),
        )


def _podstawa_ujecia(d: DaneDekretu) -> tuple[Podstawa, ...]:
    # Pkt 3 dotyczy tylko wpłat i wypłat gotówką, czekami i wekslami obcymi, więc bez konta z listy gotówkowej go nie cytujemy.
    # Pozostały zapis opiera się na zapisie w okresie (art. 20 ust. 1) i bieżącym prowadzeniu (art. 24 ust. 5 pkt 1 i 2).
    if d.konta_w_dniu:
        return (BIEZACO,)
    return (ZDARZENIE, BIEZACO_PKT_1, BIEZACO_PKT_2)


def _ujecie_na_biezaco(r: Rachunek, d: DaneDekretu) -> None:
    podstawa = _podstawa_ujecia(d)
    w_dniu = r.porownaj_dni(
        "zaksiegowano_w_dniu_operacji",
        "Zaksięgowano w dniu operacji",
        d.data_zaksiegowania,
        Relacja.ROWNE,
        d.polecenie.data_operacji,
        podstawa,
    )
    # Brak konta z `w_dniu` albo inny dzień zapisu to nie odmowa, tylko brak tego skutku.
    na_biezaco = bool(d.konta_w_dniu) and w_dniu
    opis = (
        "Konto ujmowane w dniu operacji i zapis zrobiono tego samego dnia."
        if na_biezaco
        else "Brak konta ujmowanego na bieżąco albo zapis zrobiono innego dnia."
    )
    r.ustal("na_biezaco", "Ujęte na bieżąco", na_biezaco, opis, podstawa)


def _niepelny(pole: str) -> Odmowa:
    return Odmowa(
        kod="ksiegi.dekret_niepelny",
        komunikat="Zapis nie ma wszystkich wymaganych danych.",
        co_dalej="Uzupełnij opis, numer dowodu, osobę odpowiedzialną i co najmniej dwie pozycje.",
        pole=pole,
        przepisy=(TRESC,),
    )


def _zla_kwota(pole: str) -> Odmowa:
    return Odmowa(
        kod="ksiegi.zla_kwota",
        komunikat="Kwota pozycji jest zerowa albo ma więcej niż dwa miejsca po przecinku.",
        co_dalej="Popraw kwotę.",
        pole=pole,
        przepisy=(TRESC,),
    )


def _brak_kursu() -> Odmowa:
    return Odmowa(
        kod="ksiegi.brak_kursu",
        komunikat="Pozycja w walucie nie ma kursu tej waluty.",
        co_dalej="Podaj kurs, jego dzień i źródło.",
        pole="kurs",
        przepisy=(KURS,),
    )


def _kwota_poprawna(kwota: Decimal) -> bool:
    # Kwota zerowa nic nie zapisuje, a ułamek grosza nie da się wpisać do dekretu.
    return not kwota.is_zero() and kwota == kwota.quantize(_GROSZ)


def _niepusty(tekst: str | None) -> bool:
    return tekst is not None and tekst.strip() != ""


def _w_okresie(d: DaneDekretu) -> bool:
    return d.okres.od <= d.polecenie.data_operacji <= d.okres.do


def _miesiac(dzien: date) -> tuple[int, int]:
    # Miesiąc to para roku i numeru, bo sam dzień w obrębie miesiąca się zmienia.
    return (dzien.year, dzien.month)


def _data(dzien: date) -> str:
    return f"{dzien:%d.%m.%Y}"


WYBOR_DEKRET = Wybor[DaneDekretu](
    klucz="ksiegi.dekret",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=sprawdz_dekret, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneDekretu], ...] = (WYBOR_DEKRET,)
