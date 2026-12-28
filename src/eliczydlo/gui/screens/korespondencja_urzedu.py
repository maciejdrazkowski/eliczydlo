"""Ekran „Korespondencja z urzędem” (Ordynacja podatkowa): pełnomocnictwa, interpretacje indywidualne,
pisma z terminami i informacje MDR.

Każdy zapis i odczyt woła funkcję z `klienci.polecenia`, tę samą co CLI `ordynacja` i strona. Terminy
i doręczenia liczy `podatki.ordynacja_terminy` w odczycie, więc ekran pokazuje to, co wyliczył program.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import Karta, naglowek_ekranu, zastosuj_wyglad_tabeli
from eliczydlo.gui.uklady import RzadZawijany, napis_zawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import ordynacja as podatki_ordynacja

_POL_PELNOMOCNICTWA = "korespondencja_pelnomocnictwa"
_POL_INTERPRETACJE = "korespondencja_interpretacje"
_POL_PISMA = "korespondencja_pisma"
_POL_MDR = "korespondencja_mdr"
_POL_PELNOMOCNICTWO = "korespondencja_pelnomocnictwo"
_POL_ODWOLAJ_PELNOMOCNICTWO = "korespondencja_odwolaj_pelnomocnictwo"
_POL_INTERPRETACJA = "korespondencja_interpretacja"
_POL_DORECZENIE_INTERPRETACJI = "korespondencja_doreczenie_interpretacji"
_POL_ZMIANA_INTERPRETACJI = "korespondencja_zmiana_interpretacji"
_POL_PISMO = "korespondencja_pismo"
_POL_ODPOWIEDZ = "korespondencja_odpowiedz"
_POL_ODBIOR = "korespondencja_odbior"
_POL_MDR_SCHEMAT = "korespondencja_mdr_schemat"
_POL_MDR_STOSOWANIE = "korespondencja_mdr_stosowanie"
_POL_MDR_PRZEKAZ = "korespondencja_mdr_przekaz"
_POL_MDR_OTRZYMANO = "korespondencja_mdr_otrzymano"
_POL_DNI_WYLACZONE = "korespondencja_dni_wylaczone"
_POL_ZAMKNIECIE_WNIOSKU = "korespondencja_zamkniecie_wniosku"
_POL_WYDANIE_INTERPRETACJI = "korespondencja_wydanie_interpretacji"
_POL_DOWOD_OTRZYMANIA = "korespondencja_dowod_otrzymania"
_POL_UNIEWAZNIJ = "korespondencja_uniewaznij"
_POL_ZALATW = "korespondencja_zalatw"

_ODCZYTY = (_POL_PELNOMOCNICTWA, _POL_INTERPRETACJE, _POL_PISMA, _POL_MDR)
_ZAPISY = (
    _POL_PELNOMOCNICTWO, _POL_ODWOLAJ_PELNOMOCNICTWO, _POL_INTERPRETACJA, _POL_DORECZENIE_INTERPRETACJI,
    _POL_ZMIANA_INTERPRETACJI, _POL_PISMO, _POL_ODPOWIEDZ, _POL_ODBIOR, _POL_MDR_SCHEMAT,
    _POL_MDR_STOSOWANIE, _POL_MDR_PRZEKAZ, _POL_MDR_OTRZYMANO, _POL_DNI_WYLACZONE, _POL_ZAMKNIECIE_WNIOSKU,
    _POL_WYDANIE_INTERPRETACJI, _POL_DOWOD_OTRZYMANIA, _POL_UNIEWAZNIJ, _POL_ZALATW,
)

_RODZAJE = tuple(podatki_ordynacja.RODZAJE_PELNOMOCNICTWA.items())
_SPOSOBY_OD = tuple(podatki_ordynacja.SPOSOBY_OD_ORGANU.items())
_SPOSOBY_DO = tuple(podatki_ordynacja.SPOSOBY_DO_ORGANU.items())
# „nie dotyczy” to zwykły wybór: promotor go wskazuje, a program nie zgaduje podstawy.
_PODSTAWY = ("", "nie dotyczy"), *tuple(podatki_ordynacja.PODSTAWY_KORZYSTAJACEGO.items())
_ROLE = (("promotor", "Promotor"), ("korzystajacy", "Korzystający"))
_ROZLICZENIA = (("roczne", "Roczne"), ("kwartalne", "Kwartalne"), ("miesieczne", "Miesięczne"))
_TERMINY = (("", "bez terminu"), ("dni", "Dni"), ("miesiace", "Miesiące"))
_ZAMKNIECIA = tuple(podatki_ordynacja.ZAMKNIECIA_OPIS.items())


#: Etykieta dłuższa niż ten próg zawija się w `QLabel`: `QFormLayout` nie zawija napisu i rozpycha okno dialogu.
_DLUGOSC_ZAWIJANEJ_ETYKIETY = 60


def _etykieta_pola(tekst: str) -> str | QLabel:
    return napis_zawijany(tekst) if len(tekst) > _DLUGOSC_ZAWIJANEJ_ETYKIETY else tekst


class _FormularzDialog(QDialog):
    """Pola jednego zapisu. Lista opcji zaczyna się od pozycji „wybierz”, więc nic nie jest wybrane z góry,
    a OK nie przechodzi, dopóki nie wybrano. Pole tekstowe musi być wypełnione, chyba że jest w `opcjonalne`.
    Wartości poprawia usługa; dialog pilnuje tylko tego, żeby użytkownik nie zatwierdził pustego pola."""

    def __init__(
        self,
        tytul: str,
        pola: Sequence[tuple[str, str, Sequence[tuple[str, str]] | None, str]],
        parent: QWidget | None = None,
        *,
        opcjonalne: Collection[str] = (),
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._pola: dict[str, QComboBox | QLineEdit] = {}
        self._etykiety: dict[str, str] = {}
        self._opcjonalne = frozenset(opcjonalne)
        uklad = QFormLayout(self)
        uklad.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for nazwa, etykieta, opcje, domyslna in pola:
            self._etykiety[nazwa] = etykieta
            if opcje is None:
                tekst = QLineEdit(domyslna)
                self._pola[nazwa] = tekst
                uklad.addRow(_etykieta_pola(etykieta), tekst)
            else:
                wybor = QComboBox()
                # Długie opisy opcji nie mogą rozpychać dialogu: pole ma minimum liczone z długością 20 znaków.
                wybor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                wybor.setMinimumContentsLength(20)
                wybor.addItem("wybierz", None)  # pozycja 0: nic nie jest wybrane z góry
                for wartosc, opis in opcje:
                    wybor.addItem(opis, wartosc)
                self._pola[nazwa] = wybor
                uklad.addRow(_etykieta_pola(etykieta), wybor)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addRow(przyciski)

    def accept(self) -> None:
        brak = self._brakujace()
        if brak:
            QMessageBox.warning(self, self.windowTitle(), "Uzupełnij: " + "; ".join(brak) + ".")
            return
        super().accept()

    def _brakujace(self) -> list[str]:
        brak: list[str] = []
        for nazwa, pole in self._pola.items():
            if isinstance(pole, QComboBox):
                pusta = pole.currentIndex() == 0
            else:
                pusta = not pole.text().strip() and nazwa not in self._opcjonalne
            if pusta:
                brak.append(self._etykiety[nazwa])
        return brak

    def wartosci(self) -> dict[str, str]:
        wynik: dict[str, str] = {}
        for nazwa, pole in self._pola.items():
            if isinstance(pole, QComboBox):
                wynik[nazwa] = str(pole.currentData() or "")
            else:
                wynik[nazwa] = pole.text().strip()
        return wynik


def _tabela(kolumny: Sequence[str]) -> QTableWidget:
    tabela = QTableWidget(0, len(kolumny))
    tabela.setHorizontalHeaderLabels(list(kolumny))
    zastosuj_wyglad_tabeli(tabela)
    # Ekran przewija się w pionie, więc tabela nie może się ścisnąć do paska.
    tabela.setMinimumHeight(200)
    return tabela


def _wypelnij(tabela: QTableWidget, wiersze: Sequence[Sequence[str]]) -> None:
    tabela.setRowCount(len(wiersze))
    for r, wiersz in enumerate(wiersze):
        for c, tekst in enumerate(wiersz):
            tabela.setItem(r, c, QTableWidgetItem(tekst))


def _opcje(pary: Sequence[tuple[int, str]]) -> tuple[tuple[str, str], ...]:
    return tuple((str(id_), etykieta) for id_, etykieta in pary)


def _stan_pisma(w: podatki_ordynacja.Pismo) -> str:
    if w.uniewazniono is not None:
        return f"unieważnione {w.uniewazniono.isoformat()}"
    if w.zalatwione is not None:
        return f"załatwione {w.zalatwione.isoformat()}"
    return "otwarte"


def _liczba_calkowita(tekst: str) -> int | None:
    """Liczba z pola formularza, albo `None`, gdy tekst nią nie jest. Nie wolno wołać `int()` wprost: wyjątek
    w slocie Qt idzie do `sys.excepthook` i gubi wpisane pola."""
    wartosc = tekst.strip()
    return int(wartosc) if wartosc.isdecimal() else None


class EkranKorespondencjiUrzedu(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._pelnomocnictwa: tuple[podatki_ordynacja.Pelnomocnictwo, ...] = ()
        self._interpretacje: tuple[podatki_ordynacja.Interpretacja, ...] = ()
        self._pisma: tuple[podatki_ordynacja.Pismo, ...] = ()
        self._mdr: tuple[podatki_ordynacja.Mdr, ...] = ()

        glowny = uklad_przewijany(self)
        glowny.addWidget(naglowek_ekranu("Korespondencja z urzędem"))
        glowny.addWidget(napis_zawijany(
            "Pełnomocnictwa, interpretacje indywidualne, pisma z terminami i informacje MDR. "
            "Terminy liczy program z przepisów Ordynacji podatkowej (art. 12, 14d, 14o, 144a, 150)."
        ))

        self._tab_pelnomocnictw = _tabela(
            ("Nr", "Rodzaj", "Pełnomocnik", "Zakres", "Od", "Do albo odwołanie", "Numer CRPO", "Działa dziś",
             "Unieważnienie")
        )
        self._tab_interpretacji = _tabela(
            ("Nr", "Znak", "Złożony", "Opłata 40 zł do", "Termin wydania", "Wydana", "Doręczona", "Stan", "Milcząca od (art. 14o)",
             "Ochrona do (art. 14m)", "Unieważnienie")
        )
        self._tab_pism = _tabela(
            ("Nr", "Kierunek", "Organ", "Znak", "Sposób", "Zdarzenie", "Doręczenie", "Termin", "Termin zachowany", "Stan")
        )
        self._tab_mdr = _tabela(("Nr", "Rodzaj", "Rola albo rok", "NSP", "Termin", "Przekazano", "Unieważnienie"))

        glowny.addWidget(self._sekcja(
            "Pełnomocnictwa (art. 138a-138e Ordynacji)", self._tab_pelnomocnictw,
            [
                ("+ Pełnomocnictwo", self._dodaj_pelnomocnictwo),
                ("Odwołaj…", self._odwolaj_pelnomocnictwo),
                ("Unieważnij…", self._uniewaznij_pelnomocnictwo),
            ],
        ))
        glowny.addWidget(self._sekcja(
            "Interpretacje indywidualne (art. 14b-14o Ordynacji)", self._tab_interpretacji,
            [
                ("+ Wniosek", self._dodaj_interpretacje),
                ("Wpisz doręczenie…", self._doreczenie_interpretacji),
                ("Wpisz wydanie…", self._wydanie_interpretacji),
                ("Wpisz zmianę…", self._zmiana_interpretacji),
                ("Dni wyłączone…", self._dni_wylaczone_interpretacji),
                ("Zamknij wniosek…", self._zamknij_wniosek),
                ("Unieważnij…", self._uniewaznij_interpretacje),
            ],
        ))
        glowny.addWidget(self._sekcja(
            "Pisma z terminem (art. 12, 144a, 150 Ordynacji)", self._tab_pism,
            [
                ("+ Pismo od organu", self._dodaj_pismo),
                ("Odpowiedz na wezwanie…", self._odpowiedz_na_pismo),
                ("Wpisz odebranie…", self._odbior_pisma),
                ("Dopisz dowód…", self._dowod_otrzymania),
                ("Unieważnij wpis…", self._uniewaznij_pismo),
                ("Oznacz załatwione…", self._zalatw_pismo),
            ],
        ))
        glowny.addWidget(self._sekcja(
            "Schematy podatkowe MDR (art. 86b, 86c, 86j Ordynacji)", self._tab_mdr,
            [
                ("+ Schemat (MDR-1)", self._dodaj_schemat),
                ("+ Stosowanie (MDR-3)", self._dodaj_stosowanie),
                ("Wpisz przekazanie…", self._przekaz_mdr),
                ("Wpisz datę otrzymania…", self._wpisz_otrzymano_mdr),
                ("Unieważnij…", self._uniewaznij_mdr),
            ],
        ))

        # Najpierw podłączenie wyników i routera, dopiero potem pierwsze zlecenie (jak w profilach podatkowych).
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in _ODCZYTY + _ZAPISY:
            router.zarejestruj(id_polecenia, self._blad)
        self._pokaz()

    def _sekcja(self, tytul: str, tabela: QTableWidget, przyciski: list[tuple[str, object]]) -> Karta:
        karta = Karta(tytul)
        karta.dodaj(tabela)
        pojemnik = QWidget()
        # Przyciski przechodzą do następnej linii, zamiast rozpychać ekran szerokością wszystkich naraz.
        pasek = RzadZawijany(pojemnik)
        for etykieta, akcja in przyciski:
            przycisk = QPushButton(etykieta)
            przycisk.clicked.connect(akcja)
            pasek.addWidget(przycisk)
        karta.dodaj(pojemnik)
        return karta

    # --- odczyt ---

    def odswiez(self) -> None:
        """Ponowne czytanie list po zapisie w innym ekranie, po pobraniu kopii z serwera i przy wejściu na ekran."""
        self._pokaz()

    def _pokaz(self) -> None:
        for id_polecenia, funkcja in (
            (_POL_PELNOMOCNICTWA, polecenia.lista_pelnomocnictw),
            (_POL_INTERPRETACJE, polecenia.lista_interpretacji),
            (_POL_PISMA, polecenia.lista_pism),
            (_POL_MDR, polecenia.lista_mdr),
        ):
            self._kontekst.wyslij(self._watek, id_polecenia, funkcja)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        for tabela in (self._tab_pelnomocnictw, self._tab_interpretacji, self._tab_pism, self._tab_mdr):
            tabela.setRowCount(0)
        self._pokaz()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PELNOMOCNICTWA:
            self._pelnomocnictwa = tuple(wynik)  # type: ignore[arg-type]
            _wypelnij(self._tab_pelnomocnictw, [self._wiersz_pelnomocnictwa(p) for p in self._pelnomocnictwa])
        elif id_polecenia == _POL_INTERPRETACJE:
            self._interpretacje = tuple(wynik)  # type: ignore[arg-type]
            _wypelnij(self._tab_interpretacji, [self._wiersz_interpretacji(i) for i in self._interpretacje])
        elif id_polecenia == _POL_PISMA:
            self._pisma = tuple(wynik)  # type: ignore[arg-type]
            _wypelnij(self._tab_pism, [self._wiersz_pisma(w) for w in self._pisma])
        elif id_polecenia == _POL_MDR:
            self._mdr = tuple(wynik)  # type: ignore[arg-type]
            _wypelnij(self._tab_mdr, [self._wiersz_mdr(m) for m in self._mdr])
        # Wynik zapisu nic nie zmienia na ekranie: odczyty poszły za nim w kolejce (`_wyslij`).

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        pokaz_blad_domenowy(self, wyjatek)

    @staticmethod
    def _wiersz_pelnomocnictwa(p: podatki_ordynacja.Pelnomocnictwo) -> list[str]:
        koniec = (
            f"odwołane {p.data_odwolania.isoformat()}" if p.data_odwolania
            else f"do {p.data_do.isoformat()}" if p.data_do else "bez końca"
        )
        return [
            str(p.id), dict(_RODZAJE)[p.rodzaj], p.pelnomocnik, p.zakres, p.data_od.isoformat(), koniec,
            p.numer_crpo or "brak", "tak" if podatki_ordynacja.pelnomocnictwo_dziala(p, date.today()) else "nie",
            podatki_ordynacja.opis_uniewaznienia(p.uniewazniono, p.powod_uniewazniania),
        ]

    @staticmethod
    def _wiersz_interpretacji(i: podatki_ordynacja.Interpretacja) -> list[str]:
        return [
            str(i.id), i.znak, i.data_zlozenia.isoformat(), i.oplata_do.isoformat(), i.termin_wydania.isoformat(),
            i.data_wydania.isoformat() if i.data_wydania else "brak",
            i.data_doreczenia.isoformat() if i.data_doreczenia else "brak",
            podatki_ordynacja.opis_stanu_interpretacji(i),
            podatki_ordynacja.opis_milczenia(i),
            podatki_ordynacja.opis_ochrony(i),
            podatki_ordynacja.opis_uniewaznienia(i.uniewazniono, i.powod_uniewazniania),
        ]

    @staticmethod
    def _wiersz_pisma(w: podatki_ordynacja.Pismo) -> list[str]:
        sposoby = dict(_SPOSOBY_OD if w.kierunek == "od_organu" else _SPOSOBY_DO)
        zachowany = {True: "tak", False: "nie", None: "—"}[w.zachowany]
        return [
            str(w.id), "od organu" if w.kierunek == "od_organu" else "do organu", w.organ, w.znak,
            sposoby[w.sposob], w.data_zdarzenia.isoformat(),
            (w.doreczenie.isoformat() if w.doreczenie else "—")
            + (", zastępcze, brak daty odbioru" if w.doreczenie_zastepcze else ""),
            w.termin_koniec.isoformat() if w.termin_koniec else "bez terminu", zachowany, _stan_pisma(w),
        ]

    @staticmethod
    def _wiersz_mdr(m: podatki_ordynacja.Mdr) -> list[str]:
        return [
            str(m.id), "schemat (MDR-1)" if m.rodzaj == "schemat" else "stosowanie (MDR-3)",
            dict(_ROLE)[m.rola] if m.rola else f"rok {m.rok}", m.nsp or "—",
            m.termin.isoformat() if m.termin is not None else "brak daty otrzymania",
            m.przekazano.isoformat() if m.przekazano else "nie",
            podatki_ordynacja.opis_uniewaznienia(m.uniewazniono, m.powod_uniewazniania),
        ]

    # --- zapisy: każdy dialog zbiera pola, a potem woła funkcję z `klienci.polecenia` ---

    def _wyslij(self, id_polecenia: str, funkcja: Callable[..., object], opis: str, **argumenty: object) -> None:
        self._kontekst.wyslij(self._watek, id_polecenia, funkcja, opis=opis, **argumenty)
        self._pokaz()

    def _potwierdz(self, dialog: _FormularzDialog) -> dict[str, str] | None:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.wartosci()

    def _brak(self, tekst: str) -> None:
        QMessageBox.information(self, "Brak wpisów", tekst)

    def _dodaj_pelnomocnictwo(self) -> None:
        w = self._potwierdz(_FormularzDialog("Pełnomocnictwo", [
            ("rodzaj", "Rodzaj", _RODZAJE, ""),
            ("pelnomocnik", "Pełnomocnik (imię i nazwisko albo firma)", None, ""),
            ("zakres", "Zakres spraw", None, ""),
            ("data_od", "Od (RRRR-MM-DD)", None, ""),
            ("data_do", "Do (RRRR-MM-DD), gdy czasowe", None, ""),
            ("numer_crpo", "Numer CRPO, gdy już nadany", None, ""),
        ], self, opcjonalne=("data_do", "numer_crpo")))
        if w is None:
            return
        self._wyslij(
            _POL_PELNOMOCNICTWO, polecenia.zapisz_pelnomocnictwo,
            f"Pełnomocnictwo dla {w['pelnomocnik']}.",
            rodzaj=w["rodzaj"], pelnomocnik=w["pelnomocnik"], zakres=w["zakres"], data_od=w["data_od"],
            data_do=w["data_do"] or None, numer_crpo=w["numer_crpo"] or None,
        )

    def _odwolaj_pelnomocnictwo(self) -> None:
        opcje = _opcje([(p.id, f"{p.id}: {p.pelnomocnik}") for p in self._pelnomocnictwa])
        if not opcje:
            self._brak("Nie ma pełnomocnictw do odwołania.")
            return
        w = self._potwierdz(_FormularzDialog("Odwołanie pełnomocnictwa", [
            ("wpis_id", "Pełnomocnictwo", opcje, ""),
            ("data_odwolania", "Data odwołania (RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_ODWOLAJ_PELNOMOCNICTWO, polecenia.odwolaj_pelnomocnictwo, "Odwołanie pełnomocnictwa.",
            wpis_id=int(w["wpis_id"]), data_odwolania=w["data_odwolania"],
        )

    def _dodaj_interpretacje(self) -> None:
        w = self._potwierdz(_FormularzDialog("Wniosek o interpretację", [
            ("znak", "Znak sprawy", None, ""),
            ("zakres", "Zakres (stan faktyczny albo zdarzenie przyszłe)", None, ""),
            ("data_zlozenia", "Data otrzymania wniosku (RRRR-MM-DD)", None, ""),
            ("dni_wylaczone", "Dni wyłączone z art. 139 § 4 (0, gdy nie było)", None, "0"),
        ], self))
        if w is None:
            return
        dni = _liczba_calkowita(w["dni_wylaczone"])
        if dni is None:
            QMessageBox.warning(self, "Wniosek o interpretację", "Wpisz liczbę dni wyłączonych, np. 0.")
            return
        self._wyslij(
            _POL_INTERPRETACJA, polecenia.zapisz_interpretacje, f"Wniosek {w['znak']}.",
            znak=w["znak"], zakres=w["zakres"], data_zlozenia=w["data_zlozenia"],
            dni_wylaczone=dni,
        )

    def _doreczenie_interpretacji(self) -> None:
        opcje = _opcje([(i.id, f"{i.id}: {i.znak}") for i in self._interpretacje])
        if not opcje:
            self._brak("Nie ma wniosków o interpretację.")
            return
        w = self._potwierdz(_FormularzDialog("Doręczenie interpretacji", [
            ("wpis_id", "Wniosek", opcje, ""),
            ("data_doreczenia", "Data doręczenia (e-doręczenie: dzień odebrania, a bez odebrania dzień po 14 dniach od wpłynięcia)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_DORECZENIE_INTERPRETACJI, polecenia.zapisz_doreczenie_interpretacji, "Doręczenie interpretacji.",
            wpis_id=int(w["wpis_id"]), data_doreczenia=w["data_doreczenia"],
        )

    def _zmiana_interpretacji(self) -> None:
        opcje = _opcje([(i.id, f"{i.id}: {i.znak}") for i in self._interpretacje])
        if not opcje:
            self._brak("Nie ma wniosków o interpretację.")
            return
        w = self._potwierdz(_FormularzDialog("Zmiana interpretacji", [
            ("wpis_id", "Interpretacja", opcje, ""),
            ("data_zmiany", "Data doręczenia zmienionej interpretacji, stwierdzenia wygaśnięcia albo doręczenia organowi odpisu orzeczenia (RRRR-MM-DD)", None, ""),
            ("rozliczenie", "Rozliczenie podatku", _ROZLICZENIA, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_ZMIANA_INTERPRETACJI, polecenia.zapisz_zmiane_interpretacji, "Zmiana interpretacji.",
            wpis_id=int(w["wpis_id"]), data_zmiany=w["data_zmiany"], rozliczenie=w["rozliczenie"],
        )

    def _wydanie_interpretacji(self) -> None:
        opcje = _opcje([(i.id, f"{i.id}: {i.znak}") for i in self._interpretacje])
        if not opcje:
            self._brak("Nie ma wniosków o interpretację.")
            return
        w = self._potwierdz(_FormularzDialog("Wydanie interpretacji", [
            ("wpis_id", "Wniosek", opcje, ""),
            ("data_wydania", "Data wydania (przy e-doręczeniu dzień dowodu wysłania, RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_WYDANIE_INTERPRETACJI, polecenia.zapisz_wydanie_interpretacji, "Wydanie interpretacji.",
            wpis_id=int(w["wpis_id"]), data_wydania=w["data_wydania"],
        )

    def _dni_wylaczone_interpretacji(self) -> None:
        opcje = _opcje([(i.id, f"{i.id}: {i.znak}") for i in self._interpretacje])
        if not opcje:
            self._brak("Nie ma wniosków o interpretację.")
            return
        w = self._potwierdz(_FormularzDialog("Dni wyłączone z art. 139 § 4", [
            ("wpis_id", "Wniosek", opcje, ""),
            ("dni_wylaczone", "Dni wyłączone łącznie (0, gdy brak)", None, ""),
        ], self))
        if w is None:
            return
        dni = _liczba_calkowita(w["dni_wylaczone"])
        if dni is None:
            QMessageBox.warning(self, "Dni wyłączone", "Wpisz liczbę dni, np. 0.")
            return
        self._wyslij(
            _POL_DNI_WYLACZONE, polecenia.zmien_dni_wylaczone, "Dni wyłączone z art. 139 § 4.",
            wpis_id=int(w["wpis_id"]), dni_wylaczone=dni,
        )

    def _zamknij_wniosek(self) -> None:
        opcje = _opcje([(i.id, f"{i.id}: {i.znak}") for i in self._interpretacje])
        if not opcje:
            self._brak("Nie ma wniosków o interpretację.")
            return
        w = self._potwierdz(_FormularzDialog("Zamknięcie wniosku", [
            ("wpis_id", "Wniosek", opcje, ""),
            ("zamkniecie", "Zamknięcie", _ZAMKNIECIA, ""),
            ("data_zamkniecia", "Data zamknięcia (RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_ZAMKNIECIE_WNIOSKU, polecenia.zamknij_wniosek, "Zamknięcie wniosku.",
            wpis_id=int(w["wpis_id"]), zamkniecie=w["zamkniecie"], data_zamkniecia=w["data_zamkniecia"],
        )

    def _dowod_otrzymania(self) -> None:
        opcje = _opcje([
            (p.id, f"{p.id}: {p.znak}, wysłano {p.data_zdarzenia.isoformat()}")
            for p in self._pisma
            if p.kierunek == "do_organu" and p.sposob == "e_doreczenie"
            and p.dowod_otrzymania is None and p.uniewazniono is None
        ])
        if not opcje:
            self._brak("Nie ma odpowiedzi wysłanych e-doręczeniem bez dowodu otrzymania.")
            return
        w = self._potwierdz(_FormularzDialog("Dowód otrzymania", [
            ("wpis_id", "Odpowiedź wysłana e-doręczeniem", opcje, ""),
            ("data_dowodu", "Data dowodu otrzymania (RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_DOWOD_OTRZYMANIA, polecenia.dopisz_dowod_otrzymania, "Dowód otrzymania.",
            wpis_id=int(w["wpis_id"]), data_dowodu=w["data_dowodu"],
        )

    def _uniewaznij_pelnomocnictwo(self) -> None:
        self._uniewaznij_wpis(
            "pelnomocnictwo", [(p.id, f"{p.id}: {p.pelnomocnik}") for p in self._pelnomocnictwa if p.uniewazniono is None],
            "Pełnomocnictwo",
        )

    def _uniewaznij_interpretacje(self) -> None:
        self._uniewaznij_wpis(
            "interpretacja", [(i.id, f"{i.id}: {i.znak}") for i in self._interpretacje if i.uniewazniono is None],
            "Wniosek",
        )

    def _uniewaznij_pismo(self) -> None:
        self._uniewaznij_wpis(
            "pismo", [(p.id, f"{p.id}: {p.znak}") for p in self._pisma if p.uniewazniono is None], "Pismo",
        )

    def _uniewaznij_mdr(self) -> None:
        self._uniewaznij_wpis(
            "mdr",
            [(m.id, f"{m.id}: {'schemat' if m.rodzaj == 'schemat' else 'stosowanie'}") for m in self._mdr if m.uniewazniono is None],
            "Informacja",
        )

    def _uniewaznij_wpis(self, rejestr: str, opcje_wpisow: list[tuple[int, str]], etykieta: str) -> None:
        """Jedno okno i jedna funkcja usługi (`polecenia.uniewaznij_wpis`) dla wszystkich rejestrów."""
        opcje = _opcje(opcje_wpisow)
        if not opcje:
            self._brak("Nie ma wpisów do unieważnienia.")
            return
        w = self._potwierdz(_FormularzDialog("Unieważnienie wpisu", [
            ("wpis_id", etykieta, opcje, ""),
            ("data_uniewaznienia", "Data unieważnienia (RRRR-MM-DD)", None, ""),
            ("powod", "Powód, np. literówka w dacie albo dwukrotny wpis", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_UNIEWAZNIJ, polecenia.uniewaznij_wpis, "Unieważnienie wpisu.",
            rejestr=rejestr, wpis_id=int(w["wpis_id"]), data_uniewaznienia=w["data_uniewaznienia"], powod=w["powod"],
        )

    def _zalatw_pismo(self) -> None:
        opcje = _opcje([
            (p.id, f"{p.id}: {p.znak}")
            for p in self._pisma if p.uniewazniono is None and p.zalatwione is None
        ])
        if not opcje:
            self._brak("Nie ma pism do oznaczenia jako załatwione.")
            return
        w = self._potwierdz(_FormularzDialog("Pismo załatwione", [
            ("wpis_id", "Pismo", opcje, ""),
            ("data_zalatwienia", "Data załatwienia (RRRR-MM-DD)", None, ""),
            ("powod", "Powód, np. korekta deklaracji albo anulowanie przez organ", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_ZALATW, polecenia.zalatw_pismo, "Pismo załatwione.",
            wpis_id=int(w["wpis_id"]), data_zalatwienia=w["data_zalatwienia"], powod=w["powod"],
        )

    def _dodaj_pismo(self) -> None:
        w = self._potwierdz(_FormularzDialog("Pismo od organu", [
            ("organ", "Organ", None, ""),
            ("znak", "Znak pisma", None, ""),
            ("sposob", "Sposób doręczenia", _SPOSOBY_OD, ""),
            ("zdarzenie", "Doręczenie, pierwsze awizo, wpłynięcie albo umieszczenie (RRRR-MM-DD)", None, ""),
            ("odebranie", "Podjęcie przed upływem okresu (RRRR-MM-DD), gdy było", None, ""),
            ("termin_rodzaj", "Termin do wykonania, jednostka", _TERMINY, ""),
            ("termin_liczba", "Liczba dni albo miesięcy", None, ""),
        ], self, opcjonalne=("odebranie", "termin_liczba")))
        if w is None:
            return
        termin = w["termin_liczba"].strip()
        liczba = _liczba_calkowita(termin) if termin else None
        if termin and liczba is None:
            QMessageBox.warning(self, "Pismo od organu", "Liczba dni albo miesięcy musi być liczbą, np. 14.")
            return
        self._wyslij(
            _POL_PISMO, polecenia.zapisz_pismo_organu, f"Pismo od organu {w['znak']}.",
            kierunek="od_organu", organ=w["organ"], znak=w["znak"], sposob=w["sposob"],
            data_zdarzenia=w["zdarzenie"], data_odebrania=w["odebranie"] or None,
            termin_rodzaj=w["termin_rodzaj"] or None, termin_liczba=liczba,
        )

    def _odpowiedz_na_pismo(self) -> None:
        wezwania = [p for p in self._pisma if p.kierunek == "od_organu" and p.termin_koniec is not None]
        opcje = _opcje([(p.id, f"{p.id}: {p.znak}, termin {p.termin_koniec.isoformat()}") for p in wezwania if p.termin_koniec is not None])
        if not opcje:
            self._brak("Nie ma wezwań z terminem.")
            return
        w = self._potwierdz(_FormularzDialog("Odpowiedź do organu", [
            ("odpowiedz_na", "Wezwanie z terminem", opcje, ""),
            ("organ", "Organ", None, ""),
            ("znak", "Znak naszego pisma", None, ""),
            ("sposob", "Sposób wysłania", _SPOSOBY_DO, ""),
            ("nadanie", "Data nadania albo wysłania (RRRR-MM-DD)", None, ""),
            ("dowod", "Dowód otrzymania przy wysyłaniu elektronicznym (RRRR-MM-DD)", None, ""),
        ], self, opcjonalne=("dowod",)))
        if w is None:
            return
        self._wyslij(
            _POL_ODPOWIEDZ, polecenia.zapisz_pismo_organu, f"Odpowiedź do organu {w['znak']}.",
            kierunek="do_organu", organ=w["organ"], znak=w["znak"], sposob=w["sposob"],
            data_zdarzenia=w["nadanie"], dowod_otrzymania=w["dowod"] or None,
            odpowiedz_na=int(w["odpowiedz_na"]),
        )

    def _odbior_pisma(self) -> None:
        do_odbioru = [
            p for p in self._pisma
            if p.kierunek == "od_organu" and p.sposob in ("awizo", "e_doreczenie", "e_us") and p.data_odebrania is None
        ]
        opcje = _opcje([(p.id, f"{p.id}: {p.znak}, {p.sposob}") for p in do_odbioru])
        if not opcje:
            self._brak("Nie ma pism do odebrania z awizo, e-doręczeń albo e-US.")
            return
        w = self._potwierdz(_FormularzDialog("Odebranie pisma", [
            ("wpis_id", "Pismo", opcje, ""),
            ("data_odebrania", "Data odebrania (RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_ODBIOR, polecenia.zapisz_odbior_pisma, "Odebranie pisma.",
            wpis_id=int(w["wpis_id"]), data_odebrania=w["data_odebrania"],
        )

    def _dodaj_schemat(self) -> None:
        w = self._potwierdz(_FormularzDialog("Schemat podatkowy (MDR-1)", [
            ("rola", "Rola", _ROLE, ""),
            ("zdarzenie", "Najwcześniejsze zdarzenie (RRRR-MM-DD)", None, ""),
            ("podstawa", "Podstawa korzystającego (art. 86c § 1), tylko korzystający", _PODSTAWY, ""),
            ("otrzymano", "Data otrzymania informacji o obowiązku (RRRR-MM-DD), tylko przy poinformowaniu", None, ""),
        ], self, opcjonalne=("otrzymano",)))
        if w is None:
            return
        self._wyslij(
            _POL_MDR_SCHEMAT, polecenia.zapisz_mdr_schemat, "Schemat podatkowy.",
            rola=w["rola"], data_zdarzenia=w["zdarzenie"], podstawa=w["podstawa"] or None,
            data_otrzymania=w["otrzymano"] or None,
        )

    def _wpisz_otrzymano_mdr(self) -> None:
        opcje = _opcje([(m.id, f"{m.id}: schemat bez daty otrzymania") for m in self._mdr if m.termin is None])
        if not opcje:
            self._brak("Nie ma informacji MDR bez daty otrzymania.")
            return
        w = self._potwierdz(_FormularzDialog("Data otrzymania informacji MDR", [
            ("wpis_id", "Informacja", opcje, ""),
            ("data_otrzymania", "Data otrzymania informacji o obowiązku (RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_MDR_OTRZYMANO, polecenia.zapisz_mdr_otrzymano, "Data otrzymania informacji MDR.",
            wpis_id=int(w["wpis_id"]), data_otrzymania=w["data_otrzymania"],
        )

    def _dodaj_stosowanie(self) -> None:
        w = self._potwierdz(_FormularzDialog("Stosowanie schematu (MDR-3)", [
            ("koniec_okresu", "Koniec roku podatkowego albo kalendarzowego (RRRR-MM-DD)", None, ""),
            ("nsp", "Numer schematu podatkowego (NSP)", None, ""),
            ("korzysc", "Korzyść w zł, gdy wystąpiła", None, ""),
        ], self, opcjonalne=("korzysc",)))
        if w is None:
            return
        self._wyslij(
            _POL_MDR_STOSOWANIE, polecenia.zapisz_mdr_stosowanie, "Stosowanie schematu.",
            koniec_okresu=w["koniec_okresu"], nsp=w["nsp"], korzysc=w["korzysc"] or None,
        )

    def _przekaz_mdr(self) -> None:
        opcje = _opcje([(m.id, f"{m.id}: {'schemat' if m.rodzaj == 'schemat' else 'stosowanie'}") for m in self._mdr])
        if not opcje:
            self._brak("Nie ma informacji MDR do przekazania.")
            return
        w = self._potwierdz(_FormularzDialog("Przekazanie informacji MDR", [
            ("wpis_id", "Informacja", opcje, ""),
            ("data_przekazania", "Data przekazania (RRRR-MM-DD)", None, ""),
        ], self))
        if w is None:
            return
        self._wyslij(
            _POL_MDR_PRZEKAZ, polecenia.zapisz_przekazanie_mdr, "Przekazanie informacji MDR.",
            wpis_id=int(w["wpis_id"]), data_przekazania=w["data_przekazania"],
        )
