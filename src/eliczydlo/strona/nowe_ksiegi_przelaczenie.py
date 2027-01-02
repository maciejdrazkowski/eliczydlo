"""Ekran „Nowe księgi”: zgoda na raport, przełączenie, cofnięcie, aktualizacja bazy i „Dalej”.

Przełączenie i cofnięcie wykonuje wiersz poleceń w osobnym procesie. Strona zapisuje zlecenie do katalogu stanu
i kończy proces kodem 20, a ramka okna uruchamia `zlecenie-ksiag`. Strona niczego sama nie przełącza. Aktualizację
bazy strona wykonuje od razu, także na serwerze, bo kopia i migracje są w operacji rdzen.baza_aktualizuj.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.background import BackgroundTask
from starlette.datastructures import FormData
from starlette.responses import RedirectResponse, Response

from eliczydlo.moduly.rdzen.dane import AktualizujBaze
from eliczydlo.moduly.rdzen.operacje import OPERACJE_RDZENIA
from eliczydlo.operacje.deklaracja import KrokPotwierdzenia, Operacja, StanWykonania
from eliczydlo.operacje.wykonanie import Zlecenie, przygotuj, wykonaj
from eliczydlo.przeniesienie.cofniecie import PolecenieCofnij
from eliczydlo.przeniesienie.operacje import COFNIJ, WYKONAJ, ZATWIERDZ, Zatwierdz
from eliczydlo.przeniesienie.przelaczenie import PolecenieWykonaj
from eliczydlo.przeniesienie.zlecenie import CZYNNOSC_COFNIJ, CZYNNOSC_WYKONAJ, ZlecenieKsiag, usun_wynik
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.strona.awaria import KOD_MIGRACJA_NIEUDANA, strona_po_nieudanej_aktualizacji
from eliczydlo.strona.nowe_ksiegi import _adres, _config, _nowy_id, _srodowisko
from eliczydlo.strona.przeklad import komunikat_z_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony, ustawienia_z_zadania
from eliczydlo.strona.widok import CzescDanych, Czynnosc, Komunikat, Para, Potwierdzenie, RodzajCzynnosci, Ton

SZABLON = "przelaczenie.html"
# Kod wyjścia strony, po którym ramka wykonuje zlecenie (kontrakt FG, sekcja 7)
KOD_ZLECENIA = 20
# Pola potwierdzenia. Skrót podglądu niesie strona, a wiersz poleceń sam go przelicza i porównuje.
POLE_KROK = "krok"
POLE_SKROT_RAPORTU = "skrot_raportu"
POLE_SKROT_PODGLADU = "skrot_podgladu"
POLE_ID_POLECENIA = "id_polecenia"
KROK_PRZELACZ = "przelacz"
KROK_COFNIJ = "cofnij"
KOD_RAPORT_NIEAKTUALNY = "przeniesienie.raport_nieaktualny"
_BAZA_AKTUALIZUJ = next(op for op in OPERACJE_RDZENIA if op.klucz == "rdzen.baza_aktualizuj")
_WZOR_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class EkranPrzelaczenia:
    # Komunikat opisuje wynik albo odmowę, a potwierdzenie stoi na ekranie przed zapisem zlecenia
    adres_ekran: str = ""
    komunikat: Komunikat | None = None
    potwierdzenie: Potwierdzenie | None = None


def podlacz_przelaczenie(aplikacja: FastAPI, ust: UstawieniaStrony, zakoncz: Callable[[int], None]) -> None:
    # Aktualizacja bazy działa na obu trybach. Zgoda, przełączenie i cofnięcie są tylko na tym komputerze,
    # bo ramka okna czyta zlecenie z katalogu stanu. Na serwerze admin dostaje te polecenia tekstem.
    async def aktualizuj(request: Request, id: str) -> Response:
        return await _aktualizuj(request, id)

    aplikacja.add_api_route(
        "/firmy/{id}/nowe-ksiegi/aktualizuj", aktualizuj, methods=["POST"], name="nowe-ksiegi-aktualizuj"
    )
    if ust.tryb is not Tryb.LOKALNY:
        return

    def zatwierdz_ekran(request: Request, id: str) -> Response:
        return _podglad_przelaczenia(request, id, request.query_params.get(POLE_SKROT_RAPORTU, ""))

    async def zatwierdz(request: Request, id: str) -> Response:
        form = await request.form()
        if _pole(form, POLE_KROK) == KROK_PRZELACZ:
            return _zapisz_przelaczenie(
                request,
                id,
                _pole(form, POLE_SKROT_RAPORTU),
                _pole(form, POLE_SKROT_PODGLADU),
                _id_z_formularza(form),
                zakoncz,
            )
        return _zgoda(request, id, _pole(form, POLE_SKROT_RAPORTU))

    def cofnij_ekran(request: Request, id: str) -> Response:
        return _podglad_cofniecia(request, id)

    async def cofnij(request: Request, id: str) -> Response:
        form = await request.form()
        if _pole(form, POLE_KROK) == KROK_COFNIJ:
            return _zapisz_cofniecie(request, id, _pole(form, POLE_SKROT_PODGLADU), _id_z_formularza(form), zakoncz)
        return _podglad_cofniecia(request, id)

    def dalej(request: Request, id: str) -> Response:
        # „Dalej” zamyka wynik z poprzedniego startu, a firma wraca do listy firm
        _config(request, id)
        usun_wynik(_katalog_stanu(request))
        return RedirectResponse("/firmy", status_code=303)

    aplikacja.add_api_route(
        "/firmy/{id}/nowe-ksiegi/zatwierdz", zatwierdz_ekran, methods=["GET"], name="nowe-ksiegi-zatwierdz-ekran"
    )
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/zatwierdz", zatwierdz, methods=["POST"], name="nowe-ksiegi-zatwierdz")
    aplikacja.add_api_route(
        "/firmy/{id}/nowe-ksiegi/cofnij", cofnij_ekran, methods=["GET"], name="nowe-ksiegi-cofnij-ekran"
    )
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/cofnij", cofnij, methods=["POST"], name="nowe-ksiegi-cofnij")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/dalej", dalej, methods=["POST"], name="nowe-ksiegi-dalej")


def _zgoda(request: Request, id: str, skrot: str) -> Response:
    # Zgodę zapisuje operacja przeniesienia.zatwierdz. Ona odmawia, gdy skrót nie jest z ostatniego sprawdzenia
    # albo gdy sprawa jest otwarta. Dopiero po zgodzie pokazuje się podgląd przełączenia.
    if not skrot:
        return _odmowa_ekran(request, id, _brak_raportu())
    try:
        zgoda = wykonaj(
            _srodowisko(request),
            Zlecenie(
                config=_config(request, id),
                wykonawca=_wykonawca(request),
                op=ZATWIERDZ,
                dane=Zatwierdz(skrot=skrot, wybory=None),
                id_polecenia=_nowy_id(),
            ),
        )
    except Odmowa as blad:
        return _odmowa_ekran(request, id, blad.opis())
    if zgoda.stan is not StanWykonania.WYKONANE:
        return _odmowa_ekran(request, id, zgoda.odmowa or _brak_zgody())
    return _podglad_przelaczenia(request, id, skrot)


def _podglad_przelaczenia(request: Request, id: str, skrot: str) -> Response:
    if not skrot:
        return _odmowa_ekran(request, id, _brak_raportu())
    try:
        przyg = przygotuj(
            _srodowisko(request),
            _config(request, id),
            _wykonawca(request),
            WYKONAJ,
            PolecenieWykonaj(skrot_raportu=skrot),
        )
    except Odmowa as blad:
        return _odmowa_ekran(request, id, blad.opis())
    potwierdzenie = _potwierdzenie(
        id=id,
        krok=KROK_PRZELACZ,
        adres="/zatwierdz",
        etykieta="Przełącz",
        pytanie=_krok(WYKONAJ).pytanie(przyg.podglad),
        skutki=tuple(przyg.podglad.skutki),
        nazwa=WYKONAJ.nazwa,
        dane=(Para(etykieta="Raport", wartosc=skrot),),
        pola=((POLE_SKROT_RAPORTU, skrot), (POLE_SKROT_PODGLADU, przyg.skrot)),
    )
    return _strona(request, id, 200, EkranPrzelaczenia(potwierdzenie=potwierdzenie))


def _podglad_cofniecia(request: Request, id: str) -> Response:
    try:
        przyg = przygotuj(_srodowisko(request), _config(request, id), _wykonawca(request), COFNIJ, PolecenieCofnij())
    except Odmowa as blad:
        return _odmowa_ekran(request, id, blad.opis())
    potwierdzenie = _potwierdzenie(
        id=id,
        krok=KROK_COFNIJ,
        adres="/cofnij",
        etykieta="Cofnij",
        pytanie=_krok(COFNIJ).pytanie(przyg.podglad),
        skutki=tuple(przyg.podglad.skutki),
        nazwa=COFNIJ.nazwa,
        dane=(),
        pola=((POLE_SKROT_PODGLADU, przyg.skrot),),
    )
    return _strona(request, id, 200, EkranPrzelaczenia(potwierdzenie=potwierdzenie))


def _potwierdzenie(
    *,
    id: str,
    krok: str,
    adres: str,
    etykieta: str,
    pytanie: str,
    skutki: tuple[str, ...],
    nazwa: str,
    dane: tuple[Para, ...],
    pola: tuple[tuple[str, str], ...],
) -> Potwierdzenie:
    # Pole `krok` odróżnia potwierdzenie od zapisu zlecenia, bo oba idą na ten sam adres
    return Potwierdzenie(
        pytanie=pytanie,
        czesci=(CzescDanych(tytul=nazwa, dane=dane),),
        skutki=skutki,
        wykonaj=Czynnosc(
            etykieta=etykieta,
            adres=_adres(id, adres),
            rodzaj=RodzajCzynnosci.ZAPIS,
            id_polecenia=_nowy_id(),
            pola=((POLE_KROK, krok),) + pola,
            formularz=f"nowe-ksiegi-{krok}",
        ),
        wroc=Czynnosc(etykieta="Wróć", adres=_adres(id, "")),
    )


def _zapisz_przelaczenie(
    request: Request, id: str, skrot: str, skrot_podgladu: str, id_polecenia: str, zakoncz: Callable[[int], None]
) -> Response:
    if not skrot:
        return _odmowa_ekran(request, id, _brak_raportu())
    config = _config(request, id)
    try:
        przyg = przygotuj(
            _srodowisko(request), config, _wykonawca(request), WYKONAJ, PolecenieWykonaj(skrot_raportu=skrot)
        )
    except Odmowa as blad:
        return _odmowa_ekran(request, id, blad.opis())
    # Podgląd mógł się zmienić po wyświetleniu, więc przełączamy tylko to, co użytkownik zobaczył
    if przyg.skrot != skrot_podgladu:
        return _nieaktualny(request, id)
    _zapisz_zlecenie(
        request,
        ZlecenieKsiag(
            czynnosc=CZYNNOSC_WYKONAJ,
            config=str(config),
            skrot_raportu=skrot,
            potwierdzam=skrot_podgladu,
            id_polecenia=id_polecenia,
        ),
    )
    zdanie = "Przełączanie zapisane. Strona się zamknie, a program wykona przełączenie."
    return _zamknij_po_zleceniu(request, id, zdanie, zakoncz)


def _zapisz_cofniecie(
    request: Request, id: str, skrot_podgladu: str, id_polecenia: str, zakoncz: Callable[[int], None]
) -> Response:
    config = _config(request, id)
    try:
        przyg = przygotuj(_srodowisko(request), config, _wykonawca(request), COFNIJ, PolecenieCofnij())
    except Odmowa as blad:
        return _odmowa_ekran(request, id, blad.opis())
    if przyg.skrot != skrot_podgladu:
        return _nieaktualny(request, id)
    # Cofnięcie nie ma raportu, więc pole skrot_raportu zostaje puste
    _zapisz_zlecenie(
        request,
        ZlecenieKsiag(
            czynnosc=CZYNNOSC_COFNIJ,
            config=str(config),
            skrot_raportu="",
            potwierdzam=skrot_podgladu,
            id_polecenia=id_polecenia,
        ),
    )
    zdanie = "Cofnięcie zapisane. Strona się zamknie, a program wykona cofnięcie."
    return _zamknij_po_zleceniu(request, id, zdanie, zakoncz)


def _zamknij_po_zleceniu(request: Request, id: str, zdanie: str, zakoncz: Callable[[int], None]) -> Response:
    komunikat = Komunikat(ton=Ton.ZWYKLY, co_sie_stalo=zdanie, co_dalej="Zamknij to okno, gdy program się uruchomi.")
    odpowiedz = _strona(request, id, 200, EkranPrzelaczenia(komunikat=komunikat))
    # Zlecenie jest już na dysku, więc proces może się zamknąć dopiero po wysłaniu odpowiedzi
    odpowiedz.background = BackgroundTask(zakoncz, KOD_ZLECENIA)
    return odpowiedz


async def _aktualizuj(request: Request, id: str) -> Response:
    form = await request.form()
    try:
        wynik = wykonaj(
            _srodowisko(request),
            Zlecenie(
                config=_config(request, id),
                wykonawca=_wykonawca(request),
                op=_BAZA_AKTUALIZUJ,
                dane=AktualizujBaze(),
                id_polecenia=_id_z_formularza(form),
            ),
        )
    except Odmowa as blad:
        return _odmowa_ekran(request, id, blad.opis())
    if wynik.stan is StanWykonania.WYKONANE:
        # Po aktualizacji ekran liczy stan od nowa, więc wraca na zwykły ekran Nowe księgi
        return RedirectResponse(_adres(id, ""), status_code=303)
    if wynik.odmowa is not None:
        return _odmowa_ekran(request, id, wynik.odmowa)
    komunikat = Komunikat(ton=Ton.BLAD, co_sie_stalo="Aktualizacja bazy nie zakończyła się.", co_dalej="Spróbuj ponownie.")
    return _strona(request, id, 200, EkranPrzelaczenia(komunikat=komunikat))


def _zapisz_zlecenie(request: Request, zlecenie: ZlecenieKsiag) -> None:
    zlecenie.zapisz(_katalog_stanu(request))


def _katalog_stanu(request: Request) -> Path:
    stan = ustawienia_z_zadania(request).stan
    if stan is None:
        raise ValueError("Strona lokalna nie ma katalogu stanu, więc nie zapisze zlecenia ani wyniku ksiąg.")
    return stan


def _krok[D, W, R, P](op: Operacja[D, W, R, P]) -> KrokPotwierdzenia[D, P]:
    if op.potwierdzenie is None:
        raise ValueError(f"Operacja {op.klucz} nie ma potwierdzenia, a ekran przełączenia go wymaga.")
    return op.potwierdzenie


def _wykonawca(request: Request) -> Wykonawca:
    return Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA)


def _id_z_formularza(form: FormData) -> str:
    # Formularz potwierdzenia niesie id polecenia, więc powtórka tego samego zapisu trafia w ten sam wynik.
    # Zgoda z przycisku go nie niesie i dostaje nowe id.
    wartosc = _pole(form, POLE_ID_POLECENIA)
    return wartosc if _WZOR_ID.fullmatch(wartosc) else _nowy_id()


def _pole(form: FormData, nazwa: str) -> str:
    wartosc = form.get(nazwa)
    return wartosc if isinstance(wartosc, str) else ""


def _brak_raportu() -> OpisOdmowy:
    return Odmowa(
        kod=KOD_RAPORT_NIEAKTUALNY,
        komunikat="Nie ma wskazanego raportu do zatwierdzenia.",
        co_dalej="Otwórz ekran Nowe księgi, sprawdź przeniesienie i zatwierdź raport z ekranu.",
    ).opis()


def _brak_zgody() -> OpisOdmowy:
    return Odmowa(
        kod=KOD_RAPORT_NIEAKTUALNY,
        komunikat="Zgoda na raport nie została zapisana.",
        co_dalej="Sprawdź przeniesienie ponownie.",
    ).opis()


def _nieaktualny(request: Request, id: str) -> Response:
    komunikat = Komunikat(
        ton=Ton.BLAD,
        co_sie_stalo="Podgląd przełączenia zmienił się po wyświetleniu. Nic nie przełączono.",
        co_dalej="Otwórz ekran Nowe księgi, sprawdź przeniesienie i zatwierdź raport jeszcze raz.",
    )
    return _strona(request, id, 409, EkranPrzelaczenia(komunikat=komunikat))


def _odmowa_ekran(request: Request, id: str, opis: OpisOdmowy) -> Response:
    # Nieudana migracja zostawia bazę bez zmian, więc ekran awaryjny pokazuje ją z ponowieniem aktualizacji
    if opis.kod == KOD_MIGRACJA_NIEUDANA:
        return strona_po_nieudanej_aktualizacji(request, id, opis)
    return _strona(request, id, 200, EkranPrzelaczenia(komunikat=komunikat_z_odmowy(opis)))


def _strona(request: Request, id: str, status: int, e: EkranPrzelaczenia) -> Response:
    ust = ustawienia_z_zadania(request)
    rama = zbuduj_rame(request, ust, None)
    return renderuj(SZABLON, status, rama, csrf_tokenu(request), replace(e, adres_ekran=_adres(id, "")))
