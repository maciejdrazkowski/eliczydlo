"""Korespondencja z urzędem (Ordynacja podatkowa), odpowiednik `gui/screens/korespondencja_urzedu.py`.

Odczyt: `polecenia.lista_*` (ta sama funkcja co CLI `ordynacja ... lista`). Każdy POST woła funkcję
z `klienci/polecenia.py`, którą woła też CLI i okno. Walidację i daty robi usługa, strona przekazuje napisy.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="korespondencja_urzedu", sciezka="/korespondencja-urzedu")

KOLUMNY_PELNOMOCNICTW = (
    Kolumna("id", "Nr"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("pelnomocnik", "Pełnomocnik"),
    Kolumna("zakres", "Zakres"),
    Kolumna("od", "Od"),
    Kolumna("koniec", "Do albo odwołanie"),
    Kolumna("crpo", "Numer CRPO"),
    Kolumna("aktywne", "Działa dziś"),
    Kolumna("uniewaznienie", "Unieważnienie"),
)
KOLUMNY_INTERPRETACJI = (
    Kolumna("id", "Nr"),
    Kolumna("znak", "Znak"),
    Kolumna("zlozenie", "Złożony"),
    Kolumna("oplata", "Opłata 40 zł do"),
    Kolumna("termin", "Termin wydania"),
    Kolumna("wydana", "Wydana"),
    Kolumna("doreczona", "Doręczona"),
    Kolumna("stan", "Stan"),
    Kolumna("milczaca", "Milcząca od (art. 14o)"),
    Kolumna("ochrona", "Ochrona do (art. 14m)"),
    Kolumna("uniewaznienie", "Unieważnienie"),
)
KOLUMNY_PISM = (
    Kolumna("id", "Nr"),
    Kolumna("kierunek", "Kierunek"),
    Kolumna("organ", "Organ"),
    Kolumna("znak", "Znak"),
    Kolumna("sposob", "Sposób"),
    Kolumna("zdarzenie", "Zdarzenie"),
    Kolumna("doreczenie", "Doręczenie"),
    Kolumna("termin", "Termin"),
    Kolumna("zachowany", "Termin zachowany"),
    Kolumna("stan", "Stan"),
)
KOLUMNY_MDR = (
    Kolumna("id", "Nr"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("kto", "Rola albo rok"),
    Kolumna("nsp", "NSP"),
    Kolumna("termin", "Termin"),
    Kolumna("przekazano", "Przekazano"),
    Kolumna("uniewaznienie", "Unieważnienie"),
)

RODZAJE_PELNOMOCNICTW = tuple(podatki_ordynacja.RODZAJE_PELNOMOCNICTWA.items())
SPOSOBY_OD_ORGANU = tuple(podatki_ordynacja.SPOSOBY_OD_ORGANU.items())
SPOSOBY_DO_ORGANU = tuple(podatki_ordynacja.SPOSOBY_DO_ORGANU.items())
PODSTAWY_KORZYSTAJACEGO = tuple(podatki_ordynacja.PODSTAWY_KORZYSTAJACEGO.items())
ROLE_MDR = (("promotor", "Promotor"), ("korzystajacy", "Korzystający"))
ROZLICZENIA = (
    ("roczne", "Roczne (koniec roku)"),
    ("kwartalne", "Kwartalne (koniec kwartału i następny)"),
    ("miesieczne", "Miesięczne (koniec miesiąca i następny)"),
)
RODZAJE_TERMINU = (("dni", "Dni"), ("miesiace", "Miesiące"))
ZAMKNIECIA = tuple(podatki_ordynacja.ZAMKNIECIA_OPIS.items())


def _opcje(pary: list[tuple[int, str]]) -> list[tuple[str, str]]:
    return [(str(id_), etykieta) for id_, etykieta in pary]


def _liczba(tekst: str, nazwa: str, kod: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(f"„{tekst}” nie jest liczbą ({nazwa}), wpisz np. 0.", kod=kod) from None


def _stan_pisma(w: podatki_ordynacja.Pismo) -> str:
    if w.uniewazniono is not None:
        return f"unieważnione {w.uniewazniono.isoformat()}"
    if w.zalatwione is not None:
        return f"załatwione {w.zalatwione.isoformat()}"
    return "otwarte"


@router.get(EKRAN.sciezka)
def korespondencja_urzedu(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dzisiaj = kon.teraz.date()
        pelnomocnictwa = polecenia.lista_pelnomocnictw(kon.cfg, kon.conn, kontekst=kon.kontekst("korespondencja: pełnomocnictwa"))
        interpretacje = polecenia.lista_interpretacji(kon.cfg, kon.conn, kontekst=kon.kontekst("korespondencja: interpretacje"))
        pisma = polecenia.lista_pism(kon.cfg, kon.conn, kontekst=kon.kontekst("korespondencja: pisma"))
        mdr = polecenia.lista_mdr(kon.cfg, kon.conn, kontekst=kon.kontekst("korespondencja: MDR"))
        wezwania_z_terminem = [
            w for w in pisma if w.kierunek == "od_organu" and w.termin_koniec is not None
        ]
        do_odbioru = [
            w for w in pisma
            if w.kierunek == "od_organu" and w.sposob in ("awizo", "e_doreczenie", "e_us") and w.data_odebrania is None
        ]
        wiersze_pelnomocnictw = [
            {
                "id": str(p.id),
                "rodzaj": podatki_ordynacja.RODZAJE_PELNOMOCNICTWA[p.rodzaj],
                "pelnomocnik": p.pelnomocnik,
                "zakres": p.zakres,
                "od": p.data_od.isoformat(),
                "koniec": (
                    f"odwołane {p.data_odwolania.isoformat()}" if p.data_odwolania
                    else f"do {p.data_do.isoformat()}" if p.data_do else "bez końca"
                ),
                "crpo": p.numer_crpo or "brak",
                "aktywne": "tak" if podatki_ordynacja.pelnomocnictwo_dziala(p, dzisiaj) else "nie",
                "uniewaznienie": podatki_ordynacja.opis_uniewaznienia(p.uniewazniono, p.powod_uniewazniania),
            }
            for p in pelnomocnictwa
        ]
        wiersze_interpretacji = [
            {
                "id": str(i.id),
                "znak": i.znak,
                "zlozenie": i.data_zlozenia.isoformat(),
                "oplata": i.oplata_do.isoformat(),
                "termin": i.termin_wydania.isoformat(),
                "wydana": i.data_wydania.isoformat() if i.data_wydania else "brak",
                "doreczona": i.data_doreczenia.isoformat() if i.data_doreczenia else "brak",
                "stan": podatki_ordynacja.opis_stanu_interpretacji(i),
                "milczaca": podatki_ordynacja.opis_milczenia(i),
                "ochrona": podatki_ordynacja.opis_ochrony(i),
                "uniewaznienie": podatki_ordynacja.opis_uniewaznienia(i.uniewazniono, i.powod_uniewazniania),
            }
            for i in interpretacje
        ]
        wiersze_pism = [
            {
                "id": str(w.id),
                "kierunek": "od organu" if w.kierunek == "od_organu" else "do organu",
                "organ": w.organ,
                "znak": w.znak,
                "sposob": dict(SPOSOBY_OD_ORGANU if w.kierunek == "od_organu" else SPOSOBY_DO_ORGANU)[w.sposob],
                "zdarzenie": w.data_zdarzenia.isoformat(),
                "doreczenie": w.doreczenie.isoformat() if w.doreczenie else "—",
                "termin": w.termin_koniec.isoformat() if w.termin_koniec else "bez terminu",
                "zachowany": {True: "tak", False: "nie", None: "—"}[w.zachowany],
                "stan": _stan_pisma(w),
            }
            for w in pisma
        ]
        wiersze_mdr = [
            {
                "id": str(m.id),
                "rodzaj": "schemat (MDR-1)" if m.rodzaj == "schemat" else "stosowanie (MDR-3)",
                "kto": (dict(ROLE_MDR)[m.rola] if m.rola else f"rok {m.rok}"),
                "nsp": m.nsp or "—",
                "termin": m.termin.isoformat() if m.termin is not None else "brak daty otrzymania",
                "przekazano": m.przekazano.isoformat() if m.przekazano else "nie",
                "uniewaznienie": podatki_ordynacja.opis_uniewaznienia(m.uniewazniono, m.powod_uniewazniania),
            }
            for m in mdr
        ]
        return strona_ekranu(
            request,
            kon,
            "korespondencja_urzedu/lista.html",
            {
                "kolumny_pelnomocnictw": KOLUMNY_PELNOMOCNICTW,
                "pelnomocnictwa": wiersze_pelnomocnictw,
                "kolumny_interpretacji": KOLUMNY_INTERPRETACJI,
                "interpretacje": wiersze_interpretacji,
                "kolumny_pism": KOLUMNY_PISM,
                "pisma": wiersze_pism,
                "kolumny_mdr": KOLUMNY_MDR,
                "mdr": wiersze_mdr,
                "rodzaje_pelnomocnictw": RODZAJE_PELNOMOCNICTW,
                "opcje_pelnomocnictw": _opcje([(p.id, f"{p.id}: {p.pelnomocnik}") for p in pelnomocnictwa]),
                "opcje_interpretacji": _opcje([(i.id, f"{i.id}: {i.znak}") for i in interpretacje]),
                "opcje_uniewaznienia_pelnomocnictw": _opcje([
                    (p.id, f"{p.id}: {p.pelnomocnik}") for p in pelnomocnictwa if p.uniewazniono is None
                ]),
                "opcje_uniewaznienia_interpretacji": _opcje([
                    (i.id, f"{i.id}: {i.znak}") for i in interpretacje if i.uniewazniono is None
                ]),
                "opcje_uniewaznienia_mdr": _opcje([
                    (m.id, f"{m.id}: {'schemat' if m.rodzaj == 'schemat' else 'stosowanie'}")
                    for m in mdr if m.uniewazniono is None
                ]),
                "opcje_wezwan": _opcje(
                    [
                        (w.id, f"{w.id}: {w.znak}, termin {w.termin_koniec.isoformat()}")
                        for w in wezwania_z_terminem if w.termin_koniec is not None
                    ],
                ),
                "opcje_do_odbioru": _opcje(
                    [(w.id, f"{w.id}: {w.znak}, {w.sposob}") for w in do_odbioru],
                ),
                "opcje_mdr": _opcje([(m.id, f"{m.id}: {'schemat' if m.rodzaj == 'schemat' else 'stosowanie'}") for m in mdr]),
                "opcje_otrzymania_mdr": _opcje([
                    (m.id, f"{m.id}: schemat bez daty otrzymania") for m in mdr if m.termin is None
                ]),
                "sposoby_od_organu": SPOSOBY_OD_ORGANU,
                "sposoby_do_organu": SPOSOBY_DO_ORGANU,
                "rodzaje_terminu": RODZAJE_TERMINU,
                "podstawy_korzystajacego": PODSTAWY_KORZYSTAJACEGO,
                "role_mdr": ROLE_MDR,
                "rozliczenia": ROZLICZENIA,
                "zamkniecia": ZAMKNIECIA,
                "token_pelnomocnictwo": operacje.nowy_token(),
                "token_odwolanie": operacje.nowy_token(),
                "token_interpretacja": operacje.nowy_token(),
                "token_doreczenie_interpretacji": operacje.nowy_token(),
                "token_zmiana_interpretacji": operacje.nowy_token(),
                "token_dni_wylaczone": operacje.nowy_token(),
                "token_wydanie": operacje.nowy_token(),
                "token_zamkniecie": operacje.nowy_token(),
                "token_dowod": operacje.nowy_token(),
                "token_uniewaznienie_pelnomocnictwa": operacje.nowy_token(),
                "token_uniewaznienie_interpretacji": operacje.nowy_token(),
                "token_uniewaznienie_pisma": operacje.nowy_token(),
                "token_uniewaznienie_mdr": operacje.nowy_token(),
                "token_zalatwienie": operacje.nowy_token(),
                "opcje_dowod": _opcje([
                    (w.id, f"{w.id}: {w.znak}, wysłano {w.data_zdarzenia.isoformat()}")
                    for w in pisma
                    if w.kierunek == "do_organu" and w.sposob == "e_doreczenie"
                    and w.dowod_otrzymania is None and w.uniewazniono is None
                ]),
                "opcje_uniewaznienia_pisma": _opcje([(w.id, f"{w.id}: {w.znak}") for w in pisma if w.uniewazniono is None]),
                "opcje_zalatwienia": _opcje([
                    (w.id, f"{w.id}: {w.znak}")
                    for w in pisma if w.uniewazniono is None and w.zalatwione is None
                ]),
                "token_pismo": operacje.nowy_token(),
                "token_odpowiedz": operacje.nowy_token(),
                "token_odbior": operacje.nowy_token(),
                "token_mdr_schemat": operacje.nowy_token(),
                "token_mdr_stosowanie": operacje.nowy_token(),
                "token_mdr_przekaz": operacje.nowy_token(),
                "token_mdr_otrzymano": operacje.nowy_token(),
            },
        )


def _uruchom_zapis(
    request: Request, token: str, operacja: str, tytul: str, wykonaj: Callable[[KontekstEkranu], str],
    *, odnow_token: str = "",
) -> Response:
    # Każdy zapis tej trasy to jedna transakcja usługi, a odmowa pada przed INSERT-em, więc odmowa zwalnia token:
    # poprawiony formularz z tym samym tokenem wykonuje się, zamiast wracać ze starą odmową.
    # `odnow_token` (id ukrytego pola `token_operacji`) dostaje nowy token po każdej odpowiedzi, więc kolejny zapis
    # z innymi danymi to nowa operacja, a nie powtórka poprzedniego wyniku.
    return uruchom(
        request, EKRAN, operacja=operacja, tytul=tytul, token=token, wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True, odnow_token=odnow_token,
    )


@router.post(f"{EKRAN.sciezka}/pelnomocnictwo")
def dodaj_pelnomocnictwo(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    pelnomocnik: str = Form(""),
    zakres: str = Form(""),
    data_od: str = Form(""),
    data_do: str = Form(""),
    numer_crpo: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"rodzaj": rodzaj, "pełnomocnik": pelnomocnik, "zakres": zakres, "od": data_od})
        nowy_id = polecenia.zapisz_pelnomocnictwo(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: pełnomocnictwo {rodzaj}"),
            rodzaj=rodzaj, pelnomocnik=pelnomocnik, zakres=zakres, data_od=data_od,
            data_do=data_do or None, numer_crpo=numer_crpo or None,
        )
        return f"Zapisano pełnomocnictwo nr {nowy_id}."

    return _uruchom_zapis(request, token_operacji, "pelnomocnictwo_dodaj", "Pełnomocnictwo", wykonaj)


@router.post(f"{EKRAN.sciezka}/pelnomocnictwo/odwolaj")
def odwolaj_pelnomocnictwo(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_odwolania: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data odwołania": data_odwolania})
        polecenia.odwolaj_pelnomocnictwo(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: odwołanie pełnomocnictwa {wpis_id}"),
            wpis_id=wpis_id, data_odwolania=data_odwolania,
        )
        return f"Odwołano pełnomocnictwo nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "pelnomocnictwo_odwolaj", "Odwołanie pełnomocnictwa", wykonaj)


@router.post(f"{EKRAN.sciezka}/interpretacja")
def dodaj_interpretacje(
    request: Request,
    token_operacji: str = Form(""),
    znak: str = Form(""),
    zakres: str = Form(""),
    data_zlozenia: str = Form(""),
    dni_wylaczone: str = Form("0"),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"znak": znak, "zakres": zakres, "data złożenia": data_zlozenia})
        try:
            dni = int(dni_wylaczone.strip() or "0")
        except ValueError:
            raise NieprawidloweDaneError(
                f"„{dni_wylaczone}” nie jest liczbą dni, wpisz np. 0.", kod="ordynacja.zla_liczba_dni"
            )
        nowy_id = polecenia.zapisz_interpretacje(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: wniosek o interpretację"),
            znak=znak, zakres=zakres, data_zlozenia=data_zlozenia, dni_wylaczone=dni,
        )
        return f"Zapisano wniosek o interpretację nr {nowy_id}."

    return _uruchom_zapis(request, token_operacji, "interpretacja_dodaj", "Wniosek o interpretację", wykonaj)


@router.post(f"{EKRAN.sciezka}/interpretacja/doreczenie")
def doreczenie_interpretacji(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_doreczenia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data doręczenia": data_doreczenia})
        polecenia.zapisz_doreczenie_interpretacji(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: doręczenie interpretacji {wpis_id}"),
            wpis_id=wpis_id, data_doreczenia=data_doreczenia,
        )
        return f"Zapisano doręczenie interpretacji nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "interpretacja_doreczenie", "Doręczenie interpretacji", wykonaj)


@router.post(f"{EKRAN.sciezka}/interpretacja/zmiana")
def zmiana_interpretacji(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_zmiany: str = Form(""),
    rozliczenie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data zmiany": data_zmiany, "rozliczenie": rozliczenie})
        polecenia.zapisz_zmiane_interpretacji(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: zmiana interpretacji {wpis_id}"),
            wpis_id=wpis_id, data_zmiany=data_zmiany, rozliczenie=rozliczenie,
        )
        return f"Zapisano zmianę interpretacji nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "interpretacja_zmiana", "Zmiana interpretacji", wykonaj)


@router.post(f"{EKRAN.sciezka}/interpretacja/wydanie")
def wydanie_interpretacji(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_wydania: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data wydania": data_wydania})
        polecenia.zapisz_wydanie_interpretacji(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: wydanie interpretacji {wpis_id}"),
            wpis_id=wpis_id, data_wydania=data_wydania,
        )
        return f"Zapisano wydanie interpretacji nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "interpretacja_wydanie", "Wydanie interpretacji", wykonaj)


@router.post(f"{EKRAN.sciezka}/interpretacja/dni")
def dni_wylaczone_interpretacji(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    dni_wylaczone: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"dni wyłączone": dni_wylaczone})
        dni = _liczba(dni_wylaczone, "dni wyłączone z art. 139 § 4", "ordynacja.zla_liczba_dni")
        polecenia.zmien_dni_wylaczone(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: dni wyłączone {wpis_id}"),
            wpis_id=wpis_id, dni_wylaczone=dni,
        )
        return f"Zapisano dni wyłączone wniosku nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "interpretacja_dni", "Dni wyłączone", wykonaj)


@router.post(f"{EKRAN.sciezka}/interpretacja/zamknij")
def zamknij_wniosek(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    zamkniecie: str = Form(""),
    data_zamkniecia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"zamknięcie": zamkniecie, "data zamknięcia": data_zamkniecia})
        polecenia.zamknij_wniosek(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: zamknięcie wniosku {wpis_id}"),
            wpis_id=wpis_id, zamkniecie=zamkniecie, data_zamkniecia=data_zamkniecia,
        )
        return f"Zamknięto wniosek o interpretację nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "interpretacja_zamknij", "Zamknięcie wniosku", wykonaj)


@router.post(f"{EKRAN.sciezka}/pismo/dowod")
def dopisz_dowod(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_dowodu: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data dowodu": data_dowodu})
        polecenia.dopisz_dowod_otrzymania(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: dowód otrzymania {wpis_id}"),
            wpis_id=wpis_id, data_dowodu=data_dowodu,
        )
        return f"Dopisano dowód otrzymania do pisma nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "pismo_dowod", "Dowód otrzymania", wykonaj)


#: Rejestry, których wpis można unieważnić, z nazwą do dziennika.
_REJESTRY_UNIEWAZNIENIA = {
    "pelnomocnictwo": "pełnomocnictwo",
    "interpretacja": "wniosek",
    "pismo": "pismo",
    "mdr": "MDR",
}


@router.post(f"{EKRAN.sciezka}/{{rejestr}}/uniewaznij")
def uniewaznij(
    request: Request,
    rejestr: str,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_uniewaznienia: str = Form(""),
    powod: str = Form(""),
) -> Response:
    opis = _REJESTRY_UNIEWAZNIENIA.get(rejestr)
    if opis is None:
        raise HTTPException(status_code=404)

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data unieważnienia": data_uniewaznienia, "powód": powod})
        polecenia.uniewaznij_wpis(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: unieważnienie: {opis} {wpis_id}"),
            rejestr=rejestr, wpis_id=wpis_id, data_uniewaznienia=data_uniewaznienia, powod=powod,
        )
        return f"Unieważniono wpis nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, f"{rejestr}_uniewaznij", "Unieważnienie wpisu", wykonaj)


@router.post(f"{EKRAN.sciezka}/pismo/zalatw")
def zalatw_pismo(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_zalatwienia: str = Form(""),
    powod: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data załatwienia": data_zalatwienia, "powód": powod})
        polecenia.zalatw_pismo(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: załatwienie pisma {wpis_id}"),
            wpis_id=wpis_id, data_zalatwienia=data_zalatwienia, powod=powod,
        )
        return f"Oznaczono jako załatwione pismo nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "pismo_zalatw", "Oznaczenie pisma jako załatwionego", wykonaj)


@router.post(f"{EKRAN.sciezka}/pismo")
def dodaj_pismo(
    request: Request,
    token_operacji: str = Form(""),
    organ: str = Form(""),
    znak: str = Form(""),
    sposob: str = Form(""),
    zdarzenie: str = Form(""),
    odebranie: str = Form(""),
    termin_rodzaj: str = Form(""),
    termin_liczba: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"organ": organ, "znak": znak, "sposób": sposob, "data zdarzenia": zdarzenie})
        liczba: int | None = None
        if termin_liczba.strip():
            try:
                liczba = int(termin_liczba.strip())
            except ValueError:
                raise NieprawidloweDaneError(
                    f"„{termin_liczba}” nie jest liczbą, wpisz np. 7.", kod="ordynacja.zla_liczba_terminu"
                )
        nowy_id = polecenia.zapisz_pismo_organu(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: pismo od organu {znak}"),
            kierunek="od_organu", organ=organ, znak=znak, sposob=sposob, data_zdarzenia=zdarzenie,
            data_odebrania=odebranie or None,
            termin_rodzaj=termin_rodzaj or None, termin_liczba=liczba,
        )
        return f"Zapisano pismo od organu nr {nowy_id}."

    return _uruchom_zapis(request, token_operacji, "pismo_dodaj", "Pismo od organu", wykonaj)


@router.post(f"{EKRAN.sciezka}/pismo/odpowiedz")
def odpowiedz_na_pismo(
    request: Request,
    token_operacji: str = Form(""),
    odpowiedz_na: int = Form(...),
    organ: str = Form(""),
    znak: str = Form(""),
    sposob: str = Form(""),
    nadanie: str = Form(""),
    dowod: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"organ": organ, "znak": znak, "sposób": sposob, "data nadania": nadanie})
        nowy_id = polecenia.zapisz_pismo_organu(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: odpowiedź na pismo {odpowiedz_na}"),
            kierunek="do_organu", organ=organ, znak=znak, sposob=sposob, data_zdarzenia=nadanie,
            dowod_otrzymania=dowod or None, odpowiedz_na=odpowiedz_na,
        )
        return f"Zapisano odpowiedź do organu nr {nowy_id}."

    return _uruchom_zapis(request, token_operacji, "pismo_odpowiedz", "Odpowiedź do organu", wykonaj)


@router.post(f"{EKRAN.sciezka}/pismo/odbior")
def odbior_pisma(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_odebrania: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data odebrania": data_odebrania})
        polecenia.zapisz_odbior_pisma(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: odbiór pisma {wpis_id}"),
            wpis_id=wpis_id, data_odebrania=data_odebrania,
        )
        return f"Zapisano odebranie pisma nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "pismo_odbior", "Odebranie pisma", wykonaj)


@router.post(f"{EKRAN.sciezka}/mdr/schemat")
def dodaj_mdr_schemat(
    request: Request,
    token_operacji: str = Form(""),
    rola: str = Form(""),
    zdarzenie: str = Form(""),
    podstawa: str = Form(""),
    otrzymano: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"rola": rola, "data zdarzenia": zdarzenie})
        nowy_id = polecenia.zapisz_mdr_schemat(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: schemat podatkowy MDR-1"),
            rola=rola, data_zdarzenia=zdarzenie, podstawa=podstawa or None,
            data_otrzymania=otrzymano or None,
        )
        return f"Zapisano schemat podatkowy nr {nowy_id}."

    return _uruchom_zapis(request, token_operacji, "mdr_schemat", "Schemat podatkowy", wykonaj)


@router.post(f"{EKRAN.sciezka}/mdr/otrzymano")
def otrzymano_mdr(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_otrzymania: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data otrzymania": data_otrzymania})
        polecenia.zapisz_mdr_otrzymano(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: data otrzymania MDR {wpis_id}"),
            wpis_id=wpis_id, data_otrzymania=data_otrzymania,
        )
        return f"Zapisano datę otrzymania informacji MDR nr {wpis_id}."

    return _uruchom_zapis(
        request, token_operacji, "mdr_otrzymano", "Data otrzymania informacji MDR", wykonaj,
        odnow_token="tok-wynik-mdr-otrzymano",
    )


@router.post(f"{EKRAN.sciezka}/mdr/stosowanie")
def dodaj_mdr_stosowanie(
    request: Request,
    token_operacji: str = Form(""),
    koniec_okresu: str = Form(""),
    nsp: str = Form(""),
    korzysc: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"koniec roku podatkowego": koniec_okresu, "NSP": nsp})
        nowy_id = polecenia.zapisz_mdr_stosowanie(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: stosowanie schematu MDR-3"),
            koniec_okresu=koniec_okresu, nsp=nsp, korzysc=korzysc or None,
        )
        return f"Zapisano stosowanie schematu nr {nowy_id}."

    return _uruchom_zapis(request, token_operacji, "mdr_stosowanie", "Stosowanie schematu", wykonaj)


@router.post(f"{EKRAN.sciezka}/mdr/przekaz")
def przekaz_mdr(
    request: Request,
    token_operacji: str = Form(""),
    wpis_id: int = Form(...),
    data_przekazania: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data przekazania": data_przekazania})
        polecenia.zapisz_przekazanie_mdr(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: przekazanie MDR {wpis_id}"),
            wpis_id=wpis_id, data_przekazania=data_przekazania,
        )
        return f"Zapisano przekazanie informacji MDR nr {wpis_id}."

    return _uruchom_zapis(request, token_operacji, "mdr_przekaz", "Przekazanie informacji MDR", wykonaj)
