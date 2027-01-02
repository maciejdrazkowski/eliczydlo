"""Ekran awaryjny bazy firmy: przyczyna, rada i przyciski, gdy firma nie może pracować na nowych księgach.

Przyczynę czyta się z plików tak jak straż firmy. Ekran tłumaczy kod odmowy na zdanie i radę z tabeli kontraktu FG.
Odtworzenie kopii idzie wyłącznie przez operację `przeniesienie.odtworz_kopie`: lokalnie strona pokazuje jej podgląd,
a po potwierdzeniu zapisuje zlecenie i kończy proces kodem 20. Na serwerze ekran daje polecenie dla administratora.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from fastapi import FastAPI, Request
from starlette.background import BackgroundTask
from starlette.datastructures import FormData
from starlette.responses import RedirectResponse, Response

from eliczydlo.operacje.wykonanie import przygotuj
from eliczydlo.przeniesienie.operacje import ODTWORZ_KOPIE, OdtworzKopie, PodgladOdtworzenia
from eliczydlo.przeniesienie.zlecenie import CZYNNOSC_ODTWORZ_KOPIE, ZlecenieKsiag
from eliczydlo.operacje.srodowisko import stara_baza_firmy
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy, kopie
from eliczydlo.silnik.baza.stan_pliku import powod_bazy
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.rejestr_firm import WpisFirmy, wczytaj_rejestr
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy
from eliczydlo.strona.firmy import _odmowa_spoza_rejestru
from eliczydlo.strona.nowe_ksiegi import _config, _nowy_id, _srodowisko
from eliczydlo.strona.odmowy import status_odmowy, strona_odmowy
from eliczydlo.strona.przeklad import komunikat_z_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony, ustawienia_z_zadania
from eliczydlo.strona.widok import (
    CzescDanych,
    Czynnosc,
    Komunikat,
    Para,
    Potwierdzenie,
    PozycjaWyboru,
    RodzajCzynnosci,
    Ton,
)

SZABLON = "awaria.html"
# Kod wyjścia strony, po którym ramka wykonuje zlecenie (kontrakt FG, sekcja 7)
KOD_ZLECENIA = 20
# Kod odmowy nieudanej migracji: baza zostaje bez zmian, więc ekran ponawia aktualizację
KOD_MIGRACJA_NIEUDANA = "rdzen.migracja_nieudana"
KOD_DO_AKTUALIZACJI = "baza.do_aktualizacji"
KOD_W_STARYM_PROGRAMIE = "firma.w_starym_programie"
KOD_ZAGUBIONA = "przeniesienie.zagubiona"
KOD_BRAK_PLIKU = "firma.brak_pliku"
KOD_ZAJETA = "baza.zajeta"
KOD_NOWSZA = "baza.nowsza_niz_program"
KOD_USZKODZONA = "baza.uszkodzona"
# Odtworzenie z kopii ma sens tylko przy uszkodzonej albo brakującej bazie, nie przy zajętej i nowszej
_ODTWARZANE = frozenset({KOD_USZKODZONA, KOD_BRAK_PLIKU, KOD_ZAGUBIONA})
# Zdanie i rada z tabeli kontraktu FG. Dla nowszej bazy rada idzie z odmowy, bo niesie numer migracji.
_TABELA: Mapping[str, tuple[str, str]] = {
    KOD_MIGRACJA_NIEUDANA: ("Aktualizacja bazy się nie udała.", "Spróbuj ponownie. Przed aktualizacją powstała kopia."),
    KOD_ZAJETA: ("Bazę trzyma inny program. Dane są całe.", "Zamknij drugie okno programu."),
    KOD_NOWSZA: ("Baza pochodzi z nowszej wersji programu. Dane są całe.", ""),
    KOD_USZKODZONA: ("Plik bazy jest uszkodzony.", "Odtwórz kopię."),
    KOD_BRAK_PLIKU: ("Nie ma pliku bazy.", "Odtwórz kopię."),
    KOD_ZAGUBIONA: ("Nie ma pliku bazy.", "Odtwórz kopię."),
}
POLE_SKROT_PODGLADU = "skrot_podgladu"
POLE_ID_POLECENIA = "id_polecenia"
_WZOR_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class EkranAwarii:
    komunikat: Komunikat | None = None  # szablon bazowy czyta `e.komunikat`
    zdanie: str = ""
    rada: str = ""
    # „Spróbuj ponownie”: aktualizacja po nieudanej migracji, otwarcie firmy przy pozostałych przyczynach
    adres_ponow: str = ""
    id_polecenia: str = ""
    odtwarzanie: bool = False
    kopie: tuple[PozycjaWyboru, ...] = ()
    brak_kopii: str = ""
    # Na serwerze odtworzenie robi administrator poleceniem, a nie przyciskiem
    polecenia: tuple[str, ...] = ()
    potwierdzenie: Potwierdzenie | None = None
    adres_ekran: str = ""


def podlacz_awaria(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/firmy/{id}/awaria", _ekran, methods=["GET"], name="firmy-awaria")


def podlacz_odtworzenie(aplikacja: FastAPI, ust: UstawieniaStrony, zakoncz: Callable[[int], None]) -> None:
    # Odtworzenie zapisuje zlecenie dla ramki okna, więc działa tylko na tym komputerze, jak przełączenie
    if ust.tryb is not Tryb.LOKALNY:
        return

    async def podglad(request: Request, id: str, kopia: str) -> Response:
        return _podglad(request, id, kopia)

    async def zapisz(request: Request, id: str, kopia: str) -> Response:
        return await _zapisz(request, id, kopia, zakoncz)

    aplikacja.add_api_route(
        "/firmy/{id}/awaria/odtworz/{kopia}", podglad, methods=["POST"], name="firmy-awaria-odtworz-podglad"
    )
    aplikacja.add_api_route(
        "/firmy/{id}/awaria/odtworz/{kopia}/zapisz", zapisz, methods=["POST"], name="firmy-awaria-odtworz-zapisz"
    )


def strona_po_nieudanej_aktualizacji(request: Request, id: str, opis: OpisOdmowy) -> Response:
    """Ekran awaryjny po odmowie aktualizacji. Baza została bez zmian, więc ponowienie to aktualizacja."""
    return _strona(request, 200, _ekran_przyczyny(request, id, opis, None))


def _ekran(request: Request, id: str) -> Response:
    """Ekran awaryjny firmy z adresu. Firma bez przyczyny wraca na start, a firma w starym programie dostaje odmowę."""
    ust = ustawienia_z_zadania(request)
    wpis = next((w for w in wczytaj_rejestr(ust.rejestr) if w.id == id), None)
    if wpis is None:
        return strona_odmowy(request, _odmowa_spoza_rejestru().opis(), 409)
    opis = _powod_zatrzymania(wpis)
    if opis is None:
        return RedirectResponse("/", status_code=303)
    if opis.kod == KOD_DO_AKTUALIZACJI:
        return RedirectResponse(f"/firmy/{id}/nowe-ksiegi", status_code=303)
    if opis.kod == KOD_W_STARYM_PROGRAMIE:
        return strona_odmowy(request, opis, status_odmowy(opis))
    return _strona(request, 200, _ekran_przyczyny(request, id, opis, wpis))


def _ekran_przyczyny(request: Request, id: str, opis: OpisOdmowy, wpis: WpisFirmy | None) -> EkranAwarii:
    ust = ustawienia_z_zadania(request)
    zdanie, rada = _tekst(opis)
    if opis.kod == KOD_MIGRACJA_NIEUDANA:
        adres_ponow, id_polecenia = f"/firmy/{id}/nowe-ksiegi/aktualizuj", _nowy_id()
    else:
        adres_ponow, id_polecenia = f"/firmy/{id}/otworz", ""
    e = EkranAwarii(zdanie=zdanie, rada=rada, adres_ponow=adres_ponow, id_polecenia=id_polecenia)
    if opis.kod not in _ODTWARZANE or wpis is None:
        return e
    katalog = katalog_kopii_firmy(wpis.config)
    spisy = kopie(katalog)
    if not spisy:
        return replace(e, odtwarzanie=True, brak_kopii=f"W katalogu {katalog} nie ma kopii.")
    if ust.tryb is Tryb.SERWER:
        polecenia = tuple(
            f'eliczydlo przeniesienie odtworz-kopie --config "{wpis.config}" --kopia "{k.nazwa}"' for k in spisy
        )
        return replace(e, odtwarzanie=True, polecenia=polecenia)
    if tozsamosc(request).firma_id != id:
        # Kopie czyta się z configu otwartej firmy, bo odtworzenie idzie na nową, więc inna firma ich nie pokazuje
        return replace(e, odtwarzanie=True, brak_kopii="Otwórz tę firmę, żeby odtworzyć z kopii.")
    pozycje = tuple(
        PozycjaWyboru(
            etykieta="Odtwórz z tej kopii",
            adres=f"/firmy/{id}/awaria/odtworz/{k.nazwa}",
            opis=f"{k.nazwa}, utworzono {k.utworzono.isoformat()}",
        )
        for k in spisy
    )
    return replace(e, odtwarzanie=True, kopie=pozycje)


def _tekst(opis: OpisOdmowy) -> tuple[str, str]:
    if opis.kod == KOD_NOWSZA:
        return _TABELA[KOD_NOWSZA][0], opis.co_dalej
    if opis.kod in _TABELA:
        return _TABELA[opis.kod]
    # Przyczyna spoza tabeli (nośnik, prawa, nieznany błąd) mówi się zdaniem z odmowy, bez wymyślania rady
    return opis.komunikat, opis.co_dalej


def _powod_zatrzymania(wpis: WpisFirmy) -> OpisOdmowy | None:
    """Dlaczego firma nie pracuje na nowych księgach, albo `None`, gdy pracuje. Stan czyta się z plików, jak w straży."""
    try:
        stara = stara_baza_firmy(wpis.config)
        stan = stan_firmy(stara)
        if stan is StanFirmy.STARA:
            return Odmowa(
                kod=KOD_W_STARYM_PROGRAMIE,
                komunikat="Firma prowadzi księgi w starym programie. Nowe księgi jej jeszcze nie obejmują.",
                co_dalej=(
                    f'Sprawdź gotowość poleceniem `eliczydlo przeniesienie sprawdz --config "{wpis.config}"`. '
                    f'Zgodę zapisz poleceniem `eliczydlo przeniesienie zatwierdz --config "{wpis.config}" '
                    "--skrot SKROT`, "
                    "gdzie SKROT to skrót z wyniku sprawdzenia. "
                    f'Przełączenie zrób poleceniem `eliczydlo przeniesienie wykonaj --config "{wpis.config}"`, '
                    "gdy sprawdzenie przejdzie i zgoda będzie zapisana."
                ),
            ).opis()
        if stan is StanFirmy.ZAGUBIONA:
            return Odmowa(
                kod=KOD_ZAGUBIONA,
                komunikat="Firma przeszła do nowych ksiąg, a plik tych ksiąg zniknął.",
                co_dalej=(
                    f"Odtwórz kopię nowych ksiąg z katalogu {katalog_kopii_firmy(wpis.config)} "
                    "albo zwróć plik na miejsce."
                ),
            ).opis()
        if stan is StanFirmy.BRAK:
            return Odmowa(
                kod=KOD_BRAK_PLIKU,
                komunikat="Firma nie ma pliku ksiąg.",
                co_dalej="Sprawdź, czy katalog firmy jest na miejscu, albo załóż firmę od nowa.",
            ).opis()
        return powod_bazy(sciezka_nowej(stara), wpis.config)
    except Odmowa as blad:
        return blad.opis()


def _wykonawca(request: Request) -> Wykonawca:
    return Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA)


def _pole(form: FormData, nazwa: str) -> str:
    wartosc = form.get(nazwa)
    return wartosc if isinstance(wartosc, str) else ""


def _id_z_formularza(form: FormData) -> str:
    # Formularz potwierdzenia niesie id polecenia, więc powtórka tego samego zapisu trafia w ten sam wynik
    wartosc = _pole(form, POLE_ID_POLECENIA)
    return wartosc if _WZOR_ID.fullmatch(wartosc) else _nowy_id()


def _pytanie(podglad: PodgladOdtworzenia) -> str:
    krok = ODTWORZ_KOPIE.potwierdzenie
    if krok is None:
        raise ValueError("Operacja przeniesienie.odtworz_kopie nie ma potwierdzenia, a ekran awaryjny go wymaga.")
    return krok.pytanie(podglad)


def _podglad(request: Request, id: str, kopia: str) -> Response:
    try:
        przyg = przygotuj(
            _srodowisko(request),
            _config(request, id),
            _wykonawca(request),
            ODTWORZ_KOPIE,
            OdtworzKopie(kopia=kopia),
        )
    except Odmowa as blad:
        return _odmowa_na_ekranie(request, id, blad.opis(), 200)
    podglad = przyg.podglad
    potwierdzenie = Potwierdzenie(
        pytanie=_pytanie(podglad),
        czesci=(
            CzescDanych(
                tytul="Odtworzenie z kopii",
                dane=(
                    Para(etykieta="Kopia", wartosc=podglad.kopia),
                    Para(etykieta="Utworzono", wartosc=podglad.utworzono),
                    Para(etykieta="Ostatni wpis", wartosc=podglad.ostatni_wpis),
                ),
            ),
        ),
        skutki=podglad.skutki,
        wykonaj=Czynnosc(
            etykieta="Odtwórz",
            adres=f"/firmy/{id}/awaria/odtworz/{kopia}/zapisz",
            rodzaj=RodzajCzynnosci.ZAPIS,
            id_polecenia=_nowy_id(),
            pola=((POLE_SKROT_PODGLADU, przyg.skrot),),
            formularz="awaria-odtworz",
        ),
        wroc=Czynnosc(etykieta="Wróć", adres=f"/firmy/{id}/awaria"),
    )
    return _strona(request, 200, EkranAwarii(potwierdzenie=potwierdzenie, adres_ekran=f"/firmy/{id}/awaria"))


async def _zapisz(request: Request, id: str, kopia: str, zakoncz: Callable[[int], None]) -> Response:
    form = await request.form()
    config = _config(request, id)
    try:
        przyg = przygotuj(_srodowisko(request), config, _wykonawca(request), ODTWORZ_KOPIE, OdtworzKopie(kopia=kopia))
    except Odmowa as blad:
        return _odmowa_na_ekranie(request, id, blad.opis(), 200)
    # Podgląd mógł się zmienić po wyświetleniu, więc odtwarzamy tylko to, co użytkownik zobaczył
    if przyg.skrot != _pole(form, POLE_SKROT_PODGLADU):
        opis = Odmowa(
            kod="przeniesienie.podglad_zmieniony",
            komunikat="Podgląd odtworzenia zmienił się po wyświetleniu. Nic nie odtworzono.",
            co_dalej="Otwórz ekran awaryjny i wybierz kopię jeszcze raz.",
        ).opis()
        return _odmowa_na_ekranie(request, id, opis, 409)
    stan = ustawienia_z_zadania(request).stan
    if stan is None:
        raise ValueError("Strona lokalna nie ma katalogu stanu, więc nie zapisze zlecenia odtworzenia.")
    ZlecenieKsiag(
        czynnosc=CZYNNOSC_ODTWORZ_KOPIE,
        config=str(config),
        skrot_raportu="",
        potwierdzam=przyg.skrot,
        id_polecenia=_id_z_formularza(form),
        kopia=kopia,
    ).zapisz(stan)
    komunikat = Komunikat(
        ton=Ton.ZWYKLY,
        co_sie_stalo="Odtworzenie zapisane. Strona się zamknie, a program odtworzy bazę z kopii.",
        co_dalej="Zamknij to okno, gdy program się uruchomi.",
    )
    odpowiedz = _strona(request, 200, EkranAwarii(komunikat=komunikat))
    # Zlecenie jest już na dysku, więc proces może się zamknąć dopiero po wysłaniu odpowiedzi
    odpowiedz.background = BackgroundTask(zakoncz, KOD_ZLECENIA)
    return odpowiedz


def _odmowa_na_ekranie(request: Request, id: str, opis: OpisOdmowy, status: int) -> Response:
    e = EkranAwarii(komunikat=komunikat_z_odmowy(opis), adres_ekran=f"/firmy/{id}/awaria")
    return _strona(request, status, e)


def _strona(request: Request, status: int, e: EkranAwarii) -> Response:
    rama = zbuduj_rame(request, ustawienia_z_zadania(request), None)
    return renderuj(SZABLON, status, rama, csrf_tokenu(request), e)
