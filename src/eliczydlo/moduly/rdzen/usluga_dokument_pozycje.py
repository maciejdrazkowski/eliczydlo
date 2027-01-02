"""Pozycje miesiąca z dokumentów rdzenia: skany do przypięcia i pary do rozstrzygnięcia.

Propozycja nic nie zapisuje. `przyjmij_pozycje` wykonuje zapisy w transakcji wołającego, a `cofnij_pozycje`
otwiera własną. Usługa czyta tylko usługi rdzenia, nigdy ich tabel.
"""

from __future__ import annotations

import hashlib
from datetime import date

from eliczydlo.moduly.rdzen import usluga_dokument_szukaj, usluga_dokumenty, usluga_duplikaty
from eliczydlo.moduly.rdzen.dane_dokument_pozycje import (
    KOD_DUPLIKAT,
    KOD_NIE_DUPLIKAT,
    KOD_WYBIERZ,
    ZRODLO,
    adres_dokumentu,
    id_pary,
    kod_przypniecia,
    rozbierz_id_pary,
    rozbierz_kod_przypniecia,
)
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    CzescDokumentow,
    Dokument,
    OdepnijDokument,
    PokazDokumenty,
    PrzypnijDokument,
    RodzajDokumentu,
    SzukajWpisu,
    TrafienieWpisu,
)
from eliczydlo.moduly.rdzen.dane_duplikaty import (
    ParaDokumentow,
    PokazPary,
    PokazRozstrzygniete,
    Rozstrzygniecie,
    RozstrzygnijPare,
    nazwa_dokumentu,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.propozycja import (
    GrupaPozycji,
    ParaPozycji,
    PozycjaMiesiaca,
    SkutekPozycji,
    WariantPozycji,
    WyborPozycji,
)
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA

KODY_ODMOW: tuple[str, ...] = ("rdzen.duplikat_w_dokumentach", "rdzen.pozycja_kod_nieznany")

# Środek trwały jest w tabeli dozwolonych par, ale jego wpisów nie da się szukać. Pomijam go, żeby nie zgadywać.
_CELE_SZUKANE = frozenset(
    {
        CelDokumentu.FAKTURA_SPRZEDAZY,
        CelDokumentu.FAKTURA_ZAKUPU,
        CelDokumentu.WYCIAG,
        CelDokumentu.WPLATA,
        CelDokumentu.UMOWA,
    },
)


def pozycje_miesiaca(k: Kontekst, okres: Okres) -> tuple[PozycjaMiesiaca, ...]:
    ukryte = usluga_duplikaty.ukryte(k)
    wynik: list[PozycjaMiesiaca] = []
    for dokument in _skany(k):
        if dokument.id in ukryte or not okres.zawiera(_dzien(dokument)):
            continue
        pozycja = _pozycja_skanu(k, dokument)
        if pozycja is not None:
            wynik.append(pozycja)
    for para in usluga_duplikaty.pary_duplikatow(k, PokazPary(okres)).wiersze:
        wynik.append(_pozycja_pary(para))
    return tuple(wynik)


def przyjmij_pozycje(k: Kontekst, okres: Okres, wybory: tuple[WyborPozycji, ...]) -> tuple[SkutekPozycji, ...]:
    """Zapisuje wybory w transakcji wołającego. Wybór spoza pozycji okresu albo z obcym kodem to odmowa."""
    dostepne = {(pozycja.zrodlo, pozycja.id): pozycja for pozycja in pozycje_miesiaca(k, okres)}
    wynik: list[SkutekPozycji] = []
    for wybor in wybory:
        pozycja = dostepne.get((wybor.zrodlo, wybor.id))
        if pozycja is None or wybor.kod not in _kody_przyjecia(pozycja):
            raise Odmowa(
                kod="rdzen.pozycja_kod_nieznany",
                komunikat="Tej pozycji nie ma w tym miesiącu albo wybrany sposób ujęcia do niej nie pasuje.",
                co_dalej="Wybierz pozycję z listy.",
                pole="kod",
            )
        wynik.append(_przyjmij_jedna(k, wybor))
    return tuple(wynik)


def skutek_trwa(k: Kontekst, para: ParaPozycji) -> bool:
    if rozbierz_id_pary(para.id) is not None:
        a_id, b_id = _ids_pary(para)
        return any(
            w.a.id == a_id and w.b.id == b_id
            for w in usluga_duplikaty.rozstrzygniete(k, PokazRozstrzygniete()).wiersze
        )
    return usluga_dokumenty.dokument(k, _id_dokumentu(para)).cel is not None


def cofnij_pozycje(k: Kontekst, para: ParaPozycji, powod: str) -> tuple[str, ...]:
    """Odpina skan. Decyzję o parze cofa się na liście par, nie tutaj."""
    if rozbierz_id_pary(para.id) is not None:
        raise Odmowa(
            kod="rdzen.duplikat_w_dokumentach",
            komunikat="Decyzję o parze zmienia się w Dokumentach.",
            co_dalej="Cofnij decyzję na liście par.",
        )
    with transakcja(k.conn):
        usluga_dokumenty.odepnij_w_transakcji(k, OdepnijDokument(dokument_id=_id_dokumentu(para), powod=powod))
    return ("Skan odpięty.",)


def adres_pozycji(k: Kontekst, para: ParaPozycji) -> str:
    del k
    if rozbierz_id_pary(para.id) is not None:
        a_id, _ = _ids_pary(para)
        return adres_dokumentu(a_id)
    return adres_dokumentu(_id_dokumentu(para))


def _skany(k: Kontekst) -> tuple[Dokument, ...]:
    """Dokumenty bez daty albo bez wpisu, bez powtórek, po numerze dokumentu."""
    wg_id: dict[int, Dokument] = {}
    for czesc in (CzescDokumentow.BEZ_DATY, CzescDokumentow.BEZ_WPISU):
        for dokument in usluga_dokumenty.dokumenty(k, PokazDokumenty(czesc)).wiersze:
            wg_id.setdefault(dokument.id, dokument)
    return tuple(wg_id[id_] for id_ in sorted(wg_id))


def _dzien(dokument: Dokument) -> date:
    # Bez daty dokumentu liczy się dzień dodania w czasie polskim, bo tak dzień widzi użytkownik.
    return dokument.data_dokumentu or dokument.dodano.astimezone(WARSZAWA).date()


def _cele_dla(rodzaj: RodzajDokumentu) -> tuple[CelDokumentu, ...]:
    return tuple(
        cel for cel, rodzaje in usluga_dokumenty.DOZWOLONE_PARY.items() if rodzaj in rodzaje and cel in _CELE_SZUKANE
    )


def _trafienia_po_numerze(k: Kontekst, dokument: Dokument) -> tuple[tuple[CelDokumentu, TrafienieWpisu], ...]:
    """Wpisy o dokładnie tym numerze we wszystkich celach, do których można przypiąć ten rodzaj dokumentu."""
    numer = dokument.numer_dokumentu
    if numer is None:
        return ()
    wynik: list[tuple[CelDokumentu, TrafienieWpisu]] = []
    for cel in _cele_dla(dokument.rodzaj):
        szukaj = SzukajWpisu(cel=cel, tekst=numer, kwota=None, dzien=None)
        for trafienie in usluga_dokument_szukaj.szukaj_wpisu(k, szukaj):
            if trafienie.numer == numer:
                wynik.append((cel, trafienie))
    return tuple(wynik)


def _pozycja_skanu(k: Kontekst, dokument: Dokument) -> PozycjaMiesiaca | None:
    trafienia = _trafienia_po_numerze(k, dokument)
    # Skan faktury zakupu bez zaksięgowanego zakupu o tym numerze pomija się, bo zakup ma własną pozycję.
    if dokument.rodzaj is RodzajDokumentu.FAKTURA_ZAKUPU and not any(
        t.zaksiegowany for cel, t in trafienia if cel is CelDokumentu.FAKTURA_ZAKUPU
    ):
        return None
    zgodne = tuple(
        (cel, t) for cel, t in trafienia if dokument.kwota_brutto is not None and t.kwota == dokument.kwota_brutto
    )
    if len(zgodne) == 1:
        cel, trafienie = zgodne[0]
        kod = kod_przypniecia(cel, trafienie.wiersz_id)
        return _pozycja(
            dokument=dokument,
            id_=str(dokument.id),
            grupa=GrupaPozycji.SPRAWDZ,
            kod=kod,
            warianty=(),
            pytanie="",
            uwaga=f"Jeden wpis ma numer {dokument.numer_dokumentu} i tę samą kwotę.",
            do_skrotu=(kod,),
        )
    if zgodne:
        warianty = tuple(
            WariantPozycji(kod=kod_przypniecia(cel, t.wiersz_id), nazwa=t.opis) for cel, t in zgodne
        )
        uwaga = f"Wpisów z tym numerem i kwotą jest {len(zgodne)}. Wskaż właściwy."
    else:
        warianty = (WariantPozycji(kod=KOD_WYBIERZ, nazwa="Wybierz wpis w dokumentach", adres=adres_dokumentu(dokument.id)),)
        uwaga = "Nie ma wpisu z tym numerem i kwotą."
    return _pozycja(
        dokument=dokument,
        id_=str(dokument.id),
        grupa=GrupaPozycji.ODPOWIEDZ,
        kod=None,
        warianty=warianty,
        pytanie="",
        uwaga=uwaga,
        do_skrotu=tuple(kod_przypniecia(cel, t.wiersz_id) for cel, t in zgodne),
    )


def _pozycja(
    *,
    dokument: Dokument,
    id_: str,
    grupa: GrupaPozycji,
    kod: str | None,
    warianty: tuple[WariantPozycji, ...],
    pytanie: str,
    uwaga: str,
    do_skrotu: tuple[str, ...],
) -> PozycjaMiesiaca:
    return PozycjaMiesiaca(
        zrodlo=ZRODLO,
        id=id_,
        rodzaj=dokument.rodzaj.value,
        nazwa=nazwa_dokumentu(dokument),
        dzien=_dzien(dokument),
        kwota=dokument.kwota_brutto,
        waluta="PLN",
        grupa=grupa,
        kod=kod,
        warianty=warianty,
        pytanie=pytanie,
        uwaga=uwaga,
        powod=None,
        zalezy_od=(),
        wplyw_na_vat=False,
        adres=adres_dokumentu(dokument.id),
        skrot_danych=_skrot(
            dokument.numer_dokumentu or "",
            str(dokument.kwota_brutto),
            _dzien(dokument).isoformat(),
            *do_skrotu,
        ),
        operacja_reguly="",
    )


def _pozycja_pary(para: ParaDokumentow) -> PozycjaMiesiaca:
    return PozycjaMiesiaca(
        zrodlo=ZRODLO,
        id=id_pary(para.a.id, para.b.id),
        rodzaj="duplikat",
        nazwa=f"{para.pierwszy} i {para.drugi}",
        dzien=_dzien(para.b),
        kwota=para.a.kwota_brutto,
        waluta="PLN",
        grupa=GrupaPozycji.ODPOWIEDZ,
        kod=None,
        warianty=(
            WariantPozycji(kod=KOD_DUPLIKAT, nazwa="To ten sam dokument"),
            WariantPozycji(kod=KOD_NIE_DUPLIKAT, nazwa="To inny dokument"),
        ),
        pytanie="Czy to ten sam dokument?",
        uwaga=f"Zgodne: {', '.join(para.zgodne)}. Różne: {para.rozne_tekst}.",
        powod=None,
        zalezy_od=(),
        wplyw_na_vat=False,
        adres=adres_dokumentu(para.a.id),
        skrot_danych=_skrot(*para.zgodne, *para.rozne),
        operacja_reguly="",
    )


def _kody_przyjecia(pozycja: PozycjaMiesiaca) -> tuple[str, ...]:
    if pozycja.kod is not None:
        return (pozycja.kod,)
    # Wariant „wybierz” tylko otwiera ekran, więc nie jest wyborem do zapisania.
    return tuple(w.kod for w in pozycja.warianty if w.kod != KOD_WYBIERZ)


def _przyjmij_jedna(k: Kontekst, wybor: WyborPozycji) -> SkutekPozycji:
    if wybor.kod in (KOD_DUPLIKAT, KOD_NIE_DUPLIKAT):
        a_id, b_id = _ids_pary_z_id(wybor.id)
        rozstrzygniecie = Rozstrzygniecie.DUPLIKAT if wybor.kod == KOD_DUPLIKAT else Rozstrzygniecie.NIE_DUPLIKAT
        usluga_duplikaty.rozstrzygnij_pare_w_transakcji(k, RozstrzygnijPare(a_id, b_id, rozstrzygniecie))
        return SkutekPozycji(
            zrodlo=wybor.zrodlo,
            id=wybor.id,
            koszt=None,
            vat_odliczony=None,
            do_przelewu=False,
            opis="Decyzja o parze zapisana",
        )
    przypniecie = rozbierz_kod_przypniecia(wybor.kod)
    if przypniecie is None:
        raise ValueError("Kod pozycji przeszedł sprawdzenie, a nie da się go rozebrać. To błąd programu.")
    cel, wiersz_id = przypniecie
    usluga_dokumenty.przypnij_w_transakcji(
        k,
        PrzypnijDokument(dokument_id=int(wybor.id), cel=cel, wiersz_id=wiersz_id),
    )
    return SkutekPozycji(
        zrodlo=wybor.zrodlo,
        id=wybor.id,
        koszt=None,
        vat_odliczony=None,
        do_przelewu=False,
        opis="Skan przypięty",
    )


def _ids_pary(para: ParaPozycji) -> tuple[int, int]:
    return _ids_pary_z_id(para.id)


def _ids_pary_z_id(id_: str) -> tuple[int, int]:
    wynik = rozbierz_id_pary(id_)
    if wynik is None:
        raise ValueError("Identyfikator pary nie ma dwóch numerów. To błąd programu.")
    return wynik


def _id_dokumentu(para: ParaPozycji) -> int:
    return int(para.id)


def _skrot(*czesci: str) -> str:
    return hashlib.sha256("\n".join(czesci).encode("utf-8")).hexdigest()
