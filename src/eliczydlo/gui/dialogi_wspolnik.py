"""Panel „Wspólnik jednoosobowej spółki z o.o.” na ekranie Podatki, pod zgłoszeniami ZUS.

Wpis spółki do KRS, wykreślenie z KRS, tytuł składek przy zbiegu z JDG i składka zdrowotna wspólnika za miesiąc.
Każdy woła funkcję z `klienci/polecenia.py` (`zapisz_okres_wspolnika`, `zamknij_okres_wspolnika`,
`ustaw_tytul_skladek_wspolnika`, `pobierz_skladke_zdrowotnej_wspolnika`), czyli tę samą co CLI `podatki wspolnik-okres`,
`podatki wspolnik-zamknij` i `podatki wspolnik-skladka`. Panel niczego nie liczy: wynik przychodzi z usługi jako tekst albo
odmowa domenowa, którą pokazuje pod przyciskiem i w oknie błędu."""

from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_OKRES = "wspolnik_zapisz_okres"
_POL_ZAMKNIJ = "wspolnik_zamknij_okres"
_POL_SKLADKA = "wspolnik_skladka"
_POL_TYTUL = "wspolnik_tytul_skladek"
_POL_CHOROBOWA = "wspolnik_chorobowa"
_POL_LISTA = "wspolnik_lista_okresow"
_POL_LISTA_PO_ZAPISIE = "wspolnik_lista_okresow_po_zapisie"
_POL_POPRAW = "wspolnik_popraw_okres"
_POL_USUN = "wspolnik_usun_okres"
_POLECENIA_WPISU = (
    _POL_OKRES,
    _POL_ZAMKNIJ,
    _POL_TYTUL,
    _POL_CHOROBOWA,
    _POL_SKLADKA,
    _POL_LISTA,
    _POL_LISTA_PO_ZAPISIE,
    _POL_POPRAW,
    _POL_USUN,
)

_ZDANIE_PUSTE = (
    "Wpis spółki do KRS zakłada okres wspólnika w kartotece właściciela. Wykreślenie zamyka okres, który trwa. "
    "Składka zdrowotna wspólnika jest odrębna od składki JDG."
)
_ZDANIE_BEZ_ODPOWIEDZI_CHOROBOWEJ = (
    "Wybierz odpowiedź o dobrowolną chorobową: zgłoszona albo nie zgłoszona. Program nie wybiera jej za ciebie."
)


class PanelWspolnika(QGroupBox):
    """Grupa „Wspólnik jednoosobowej spółki z o.o.”: daty KRS, składka za miesiąc, komunikat."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__("Wspólnik jednoosobowej spółki z o.o. (kod 05 43 00)", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        #: Okresy z ostatniej listy po id: poprawka i usunięcie biorą daty wybranego okresu stąd.
        self._okresy: dict[int, Any] = {}

        self._pole_wpis = QLineEdit()
        self._pole_wpis.setObjectName("wspolnik_data_wpisu")
        self._pole_wpis.setPlaceholderText("wpis do KRS (RRRR-MM-DD)")
        self._przycisk_wpis = QPushButton("Zapisz wpis do KRS")
        self._przycisk_wpis.setObjectName("wspolnik_wpis_przycisk")

        self._pole_wykreslenie = QLineEdit()
        self._pole_wykreslenie.setObjectName("wspolnik_data_wykreslenia")
        self._pole_wykreslenie.setPlaceholderText("wykreślenie z KRS (RRRR-MM-DD)")
        self._przycisk_wykreslenie = QPushButton("Zapisz wykreślenie z KRS")
        self._przycisk_wykreslenie.setObjectName("wspolnik_wykreslenie_przycisk")

        self._wybor_tytulu = QComboBox()
        self._wybor_tytulu.setObjectName("wspolnik_tytul_skladek")
        self._wybor_tytulu.addItem("składki z działalności (JDG)", "jdg")
        self._wybor_tytulu.addItem("składki wspólnika (05 43 00)", "wspolnik")
        self._przycisk_tytulu = QPushButton("Zapisz tytuł składek")
        self._przycisk_tytulu.setObjectName("wspolnik_tytul_przycisk")

        self._wybor_chorobowej = QComboBox()
        self._wybor_chorobowej.setObjectName("wspolnik_chorobowa")
        # Pierwsza pozycja pusta: odpowiedź zapisanego okresu nie jest wartością startową, bo zapis bez wyboru
        # zmieniłby „tak” na „nie” i zdjął składkę chorobową z DRA.
        self._wybor_chorobowej.addItem("wybierz", "")
        self._wybor_chorobowej.addItem("dobrowolna chorobowa nie zgłoszona", "nie")
        self._wybor_chorobowej.addItem("dobrowolna chorobowa zgłoszona (2,45%)", "tak")
        self._przycisk_chorobowej = QPushButton("Zapisz odpowiedź o chorobową")
        self._przycisk_chorobowej.setObjectName("wspolnik_chorobowa_przycisk")

        self._wybor_okresu = QComboBox()
        self._wybor_okresu.setObjectName("wspolnik_wybor_okresu")
        self._przycisk_odswiez = QPushButton("Odśwież okresy")
        self._przycisk_odswiez.setObjectName("wspolnik_odswiez_przycisk")
        self._pole_popraw_od = QLineEdit()
        self._pole_popraw_od.setObjectName("wspolnik_popraw_od")
        self._pole_popraw_od.setPlaceholderText("poprawiony wpis do KRS (RRRR-MM-DD)")
        self._pole_popraw_do = QLineEdit()
        self._pole_popraw_do.setObjectName("wspolnik_popraw_do")
        self._pole_popraw_do.setPlaceholderText("poprawione wykreślenie (puste, gdy okres trwa)")
        self._przycisk_popraw = QPushButton("Popraw wybrany okres")
        self._przycisk_popraw.setObjectName("wspolnik_popraw_przycisk")
        self._przycisk_usun = QPushButton("Usuń wybrany okres")
        self._przycisk_usun.setObjectName("wspolnik_usun_przycisk")

        self._pole_chorobowa_od = QLineEdit()
        self._pole_chorobowa_od.setObjectName("wspolnik_chorobowa_od")
        self._pole_chorobowa_od.setPlaceholderText("dzień z wniosku do ZUS (RRRR-MM-DD, 1. dzień miesiąca)")
        self._potwierdzenie_daty = PoleWyboruZawijane(
            "Potwierdzam, że to dzień z wniosku złożonego w ZUS (także przed dzisiejszą datą)"
        )
        self._potwierdzenie_daty.setObjectName("wspolnik_chorobowa_potwierdzenie_daty")
        self._potwierdzenie_chorobowej = PoleWyboruZawijane(
            "Potwierdzam korektę DRA za rozliczone miesiące, które zmiana przelicza"
        )
        self._potwierdzenie_chorobowej.setObjectName("wspolnik_chorobowa_potwierdzenie")
        # Jedno pole dla wpisu, wykreślenia, poprawki i usunięcia: każda z tych zmian przelicza te same miesiące.
        self._potwierdzenie_okresu = PoleWyboruZawijane(
            "Potwierdzam korektę DRA za rozliczone miesiące, które zmiana okresu przelicza"
        )
        self._potwierdzenie_okresu.setObjectName("wspolnik_okres_potwierdzenie")
        self._tytul_od_poczatku = PoleWyboruZawijane("Popraw tytuł od początku okresu (zamiast od bieżącego miesiąca)")
        self._tytul_od_poczatku.setObjectName("wspolnik_tytul_od_poczatku")
        self._potwierdzenie_tytulu = PoleWyboruZawijane(
            "Potwierdzam korektę DRA za rozliczone miesiące, które zmiana tytułu od początku okresu przelicza"
        )
        self._potwierdzenie_tytulu.setObjectName("wspolnik_tytul_potwierdzenie")
        self._zgloszenie_nieaktualne = PoleWyboruZawijane(
            "Zgłoszenie ZUA/ZZA/ZWUA nie poszło do ZUS albo jest już skorygowane: zdejmij je i oznacz plik jako nieaktualny"
        )
        self._zgloszenie_nieaktualne.setObjectName("wspolnik_zgloszenie_nieaktualne")

        self._pole_miesiac = QLineEdit()
        self._pole_miesiac.setObjectName("wspolnik_miesiac")
        self._pole_miesiac.setPlaceholderText("miesiąc składki (RRRR-MM)")
        self._przycisk_skladka = QPushButton("Pokaż składkę zdrowotną wspólnika")
        self._przycisk_skladka.setObjectName("wspolnik_skladka_przycisk")

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setObjectName("wspolnik_komunikat")
        self._komunikat.setWordWrap(True)
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        uklad_wpis = QHBoxLayout()
        uklad_wpis.addWidget(QLabel("Wpis do KRS:"))
        uklad_wpis.addWidget(self._pole_wpis)
        uklad_wpis.addWidget(self._przycisk_wpis)
        uklad_wpis.addStretch()

        uklad_wykreslenie = QHBoxLayout()
        uklad_wykreslenie.addWidget(QLabel("Wykreślenie:"))
        uklad_wykreslenie.addWidget(self._pole_wykreslenie)
        uklad_wykreslenie.addWidget(self._przycisk_wykreslenie)
        uklad_wykreslenie.addStretch()

        uklad_tytulu = QHBoxLayout()
        uklad_tytulu.addWidget(QLabel("Tytuł składek przy zbiegu z JDG:"))
        uklad_tytulu.addWidget(self._wybor_tytulu)
        uklad_tytulu.addWidget(self._przycisk_tytulu)
        uklad_tytulu.addStretch()

        # Rząd zawija się na wąskim oknie, a dwa długie pola wyboru zawijają swój napis zamiast żądać jednej linii.
        uklad_chorobowej = RzadZawijany()
        uklad_chorobowej.addWidget(QLabel("Dobrowolna chorobowa (art. 11 ust. 2):"))
        uklad_chorobowej.addWidget(self._wybor_chorobowej)
        uklad_chorobowej.addWidget(QLabel("zmiana od:"))
        uklad_chorobowej.addWidget(self._pole_chorobowa_od)
        uklad_chorobowej.addWidget(self._potwierdzenie_daty)
        uklad_chorobowej.addWidget(self._potwierdzenie_chorobowej)
        uklad_chorobowej.addWidget(self._przycisk_chorobowej)
        uklad_chorobowej.addStretch()

        uklad_skladka = QHBoxLayout()
        uklad_skladka.addWidget(QLabel("Składka za miesiąc:"))
        uklad_skladka.addWidget(self._pole_miesiac)
        uklad_skladka.addWidget(self._przycisk_skladka)
        uklad_skladka.addStretch()

        uklad_okresu = QHBoxLayout()
        uklad_okresu.addWidget(QLabel("Okres wspólnika:"))
        uklad_okresu.addWidget(self._wybor_okresu)
        uklad_okresu.addWidget(self._przycisk_odswiez)
        uklad_okresu.addWidget(self._przycisk_usun)
        uklad_okresu.addStretch()

        uklad_poprawki = QHBoxLayout()
        uklad_poprawki.addWidget(QLabel("Poprawka wpisu:"))
        uklad_poprawki.addWidget(self._pole_popraw_od)
        uklad_poprawki.addWidget(self._pole_popraw_do)
        uklad_poprawki.addWidget(self._przycisk_popraw)
        uklad_poprawki.addStretch()

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_wpis)
        uklad.addLayout(uklad_wykreslenie)
        uklad.addLayout(uklad_tytulu)
        uklad.addLayout(uklad_chorobowej)
        uklad.addLayout(uklad_okresu)
        uklad.addLayout(uklad_poprawki)
        uklad.addWidget(self._tytul_od_poczatku)
        uklad.addWidget(self._potwierdzenie_tytulu)
        uklad.addWidget(self._potwierdzenie_okresu)
        uklad.addWidget(self._zgloszenie_nieaktualne)
        uklad.addLayout(uklad_skladka)
        uklad.addWidget(self._komunikat)

        self._przycisk_wpis.clicked.connect(self._zapisz_wpis)
        self._przycisk_wykreslenie.clicked.connect(self._zapisz_wykreslenie)
        self._przycisk_tytulu.clicked.connect(self._zapisz_tytul)
        self._przycisk_chorobowej.clicked.connect(self._zapisz_chorobowa)
        self._przycisk_skladka.clicked.connect(self._pokaz_skladke)
        self._przycisk_odswiez.clicked.connect(self._odswiez_okresy)
        self._przycisk_popraw.clicked.connect(self._popraw_okres)
        self._przycisk_usun.clicked.connect(self._usun_okres)
        self._wybor_okresu.currentIndexChanged.connect(self._wypelnij_pola_okresu)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_OKRES, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZAMKNIJ, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_TYTUL, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_CHOROBOWA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_SKLADKA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_LISTA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_LISTA_PO_ZAPISIE, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_POPRAW, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_USUN, self._blad)

    def wyczysc(self) -> None:
        """Stan jak tuż po zbudowaniu, też po przełączeniu podmiotu."""
        self._pole_wpis.clear()
        self._pole_wykreslenie.clear()
        self._pole_chorobowa_od.clear()
        self._potwierdzenie_daty.setChecked(False)
        self._potwierdzenie_chorobowej.setChecked(False)
        self._potwierdzenie_okresu.setChecked(False)
        self._tytul_od_poczatku.setChecked(False)
        self._potwierdzenie_tytulu.setChecked(False)
        self._zgloszenie_nieaktualne.setChecked(False)
        self._pole_miesiac.clear()
        self._wybor_okresu.clear()
        self._pole_popraw_od.clear()
        self._pole_popraw_do.clear()
        self._komunikat.setText(_ZDANIE_PUSTE)

    def _zapisz_wpis(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_OKRES,
            polecenia.zapisz_okres_wspolnika,
            obowiazuje_od_tekst=self._pole_wpis.text().strip(),
            obowiazuje_do_tekst=self._pole_wykreslenie.text().strip() or None,
            potwierdzam_korekte_dra=self._potwierdzenie_okresu.isChecked(),
            opis="Wpis wspólnika do KRS",
        )

    def _zapisz_wykreslenie(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ,
            polecenia.zamknij_okres_wspolnika,
            obowiazuje_do_tekst=self._pole_wykreslenie.text().strip(),
            potwierdzam_korekte_dra=self._potwierdzenie_okresu.isChecked(),
            opis="Wykreślenie wspólnika z KRS",
        )

    def _zapisz_tytul(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_TYTUL,
            polecenia.ustaw_tytul_skladek_wspolnika,
            tytul_skladek_tekst=str(self._wybor_tytulu.currentData()),
            od_poczatku=self._tytul_od_poczatku.isChecked(),
            potwierdzam_korekte_dra=self._potwierdzenie_tytulu.isChecked(),
            opis="Tytuł składek wspólnika",
        )

    def _zapisz_chorobowa(self) -> None:
        if not (self._wybor_chorobowej.currentData() or ""):
            self._komunikat.setText(_ZDANIE_BEZ_ODPOWIEDZI_CHOROBOWEJ)
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_CHOROBOWA,
            polecenia.ustaw_chorobowa_wspolnika,
            chorobowa_tekst=str(self._wybor_chorobowej.currentData()),
            od_miesiaca_tekst=self._pole_chorobowa_od.text().strip() or None,
            potwierdzam_korekte_dra=self._potwierdzenie_chorobowej.isChecked(),
            potwierdzam_date_z_wniosku=self._potwierdzenie_daty.isChecked(),
            opis="Dobrowolna chorobowa wspólnika",
        )

    def _odswiez_okresy(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.lista_okresow_wspolnika, opis="Okresy wspólnika")

    def _wczytaj_okresy_po_zapisie(self) -> None:
        # Osobny identyfikator: wynik tej listy uzupełnia wybór okresów, ale nie nadpisuje potwierdzenia zapisu.
        self._kontekst.wyslij(
            self._watek, _POL_LISTA_PO_ZAPISIE, polecenia.lista_okresow_wspolnika, opis="Okresy wspólnika"
        )

    def _wypelnij_pola_okresu(self, _indeks: int) -> None:
        """Po wyborze okresu pola poprawki pokazują jego daty, żeby pusty koniec nie oznaczał cicho okresu trwającego."""
        okres = self._okresy.get(self._wybor_okresu.currentData())
        if okres is None:
            return
        self._pole_popraw_od.setText(okres.obowiazuje_od.isoformat())
        self._pole_popraw_do.setText("" if okres.obowiazuje_do is None else okres.obowiazuje_do.isoformat())

    def _popraw_okres(self) -> None:
        numer = self._wybor_okresu.currentData()
        if numer is None:
            self._komunikat.setText("Brak okresu do poprawki: odśwież listę okresów.")
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW,
            polecenia.popraw_okres_wspolnika,
            okres_id=int(numer),
            obowiazuje_od_tekst=self._pole_popraw_od.text().strip(),
            obowiazuje_do_tekst=self._pole_popraw_do.text().strip(),
            potwierdzam_korekte_dra=self._potwierdzenie_okresu.isChecked(),
            zgloszenie_niewyslane_albo_skorygowane=self._zgloszenie_nieaktualne.isChecked(),
            opis="Poprawka okresu wspólnika",
        )

    def _usun_okres(self) -> None:
        numer = self._wybor_okresu.currentData()
        if numer is None:
            self._komunikat.setText("Brak okresu do usunięcia: odśwież listę okresów.")
            return
        okres = self._okresy[int(numer)]
        do = okres.obowiazuje_do.isoformat() if okres.obowiazuje_do is not None else "bez końca"
        # Usunięcie zabiera tytuł składek i odpowiedź o chorobową tego okresu, a nie ma cofnięcia.
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie okresu wspólnika",
            f"Usunąć okres wspólnika nr {numer} (od {okres.obowiazuje_od.isoformat()}, do {do})? "
            "Razem z nim znika tytuł składek i odpowiedź o chorobową tego okresu. Nie ma cofnięcia.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN,
            polecenia.usun_okres_wspolnika,
            okres_id=int(numer),
            potwierdzam_korekte_dra=self._potwierdzenie_okresu.isChecked(),
            opis="Usunięcie okresu wspólnika",
        )

    def _wypelnij_okresy(self, okresy: Any) -> int:
        self._wybor_okresu.clear()
        self._okresy = {}
        lista = tuple(okresy)
        for okres in lista:
            do = okres.obowiazuje_do.isoformat() if okres.obowiazuje_do is not None else "bez końca"
            self._okresy[okres.id] = okres
            self._wybor_okresu.addItem(
                f"nr {okres.id}: od {okres.obowiazuje_od.isoformat()}, do {do}", okres.id
            )
        return len(lista)

    def _pokaz_skladke(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_SKLADKA,
            polecenia.pobierz_skladke_zdrowotnej_wspolnika,
            miesiac=self._pole_miesiac.text().strip(),
            opis="Składka zdrowotna wspólnika",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in _POLECENIA_WPISU or not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SKLADKA:
            self._komunikat.setText(str(wynik))
        elif id_polecenia == _POL_LISTA:
            self._komunikat.setText(f"Okresy wspólnika: {self._wypelnij_okresy(wynik)}.")
        elif id_polecenia == _POL_LISTA_PO_ZAPISIE:
            self._wypelnij_okresy(wynik)
        elif id_polecenia == _POL_TYTUL:
            self._komunikat.setText(str(wynik))
            self._tytul_od_poczatku.setChecked(False)
            self._potwierdzenie_tytulu.setChecked(False)
        elif id_polecenia == _POL_CHOROBOWA:
            self._komunikat.setText(str(wynik))
            # Potwierdzenia i data dotyczą zapisanej odpowiedzi: następna zmiana ma wymagać ich od nowa.
            self._potwierdzenie_daty.setChecked(False)
            self._potwierdzenie_chorobowej.setChecked(False)
            self._pole_chorobowa_od.clear()
            self._wybor_chorobowej.setCurrentIndex(0)
        elif id_polecenia == _POL_OKRES:
            numer, uwagi = cast(tuple[int, tuple[str, ...]], wynik)
            self._komunikat.setText(" ".join((f"Zapisano wpis wspólnika do KRS (okres nr {numer}).", *uwagi)))
            self._potwierdzenie_okresu.setChecked(False)
            self._wczytaj_okresy_po_zapisie()
        elif id_polecenia == _POL_ZAMKNIJ:
            numer, uwagi = cast(tuple[int, tuple[str, ...]], wynik)
            self._komunikat.setText(
                " ".join((f"Zapisano wykreślenie wspólnika z KRS (okres nr {numer}).", *uwagi))
            )
            self._potwierdzenie_okresu.setChecked(False)
            self._wczytaj_okresy_po_zapisie()
        elif id_polecenia == _POL_POPRAW:
            numer, uwagi = cast(tuple[int, tuple[str, ...]], wynik)
            self._komunikat.setText(" ".join((f"Poprawiono okres wspólnika nr {numer}.", *uwagi)))
            self._potwierdzenie_okresu.setChecked(False)
            self._zgloszenie_nieaktualne.setChecked(False)
            self._wczytaj_okresy_po_zapisie()
        else:
            numer, uwagi = cast(tuple[int, tuple[str, ...]], wynik)
            self._komunikat.setText(" ".join((f"Usunięto okres wspólnika nr {numer}.", *uwagi)))
            self._potwierdzenie_okresu.setChecked(False)
            self._wczytaj_okresy_po_zapisie()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._komunikat.setText(f"Nie wykonano. {wyjatek}")
        pokaz_blad_domenowy(self, wyjatek)
