"""Panel „Zeznanie PIT-36 XML” na ekranie Podatki: zeznanie PIT-36(32) za rok z
załącznikiem PIT/O oraz ulgi wpisywane przez człowieka (migracja 0122).

Każdy przycisk woła funkcję z `polecenia` na wątku roboczym — te same funkcje co
CLI `podatki pit36-xml` i `podatki pit36-ulgi` oraz strona `/podatki/pit36-xml`.
Okno niczego nie liczy: pokazuje wynik usługi (ścieżkę, SHA-256, wydruk kontrolny)
i aktualną listę ulg z bazy. Odmowa domeny wraca wyjątkiem i zostaje pod przyciskiem.

Panel ma własną powłokę (`PowlokaEkranu`), żeby odpowiedzi nie mieszały się z kolejką
rewizji ekranu, i sam czyści się przy przełączeniu podmiotu.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.watek_bazy import WatekBazy

if TYPE_CHECKING:
    from eliczydlo.podatki.pit36_ulgi import UlgiZeznania
    from eliczydlo.uslugi.podatki import ZeznaniePit36Xml

_POL_ZEZNANIE = "podatki_pit36_xml"
_POL_ULGI = "podatki_pit36_ulgi_odczyt"
_POL_ULGA_DODAJ = "podatki_pit36_ulga_dodaj"
_POL_ULGA_USUN = "podatki_pit36_ulga_usun"

_RODZAJE_ULG = ("dziecko", "ikze", "darowizna", "internet")
_RODZAJE_DAROWIZN = ("pozytku", "kultu", "krwiodawstwa", "ksztalcenia", "odbudowy", "odrebna")

_ZDANIE_PUSTE = (
    "Plik powstaje po kliknięciu: program zapisuje zeznanie PIT-36(32) za rok jako XML wzoru "
    "z CRD (z załącznikiem PIT/O, gdy są ulgi), sprawdza go schematem XSD i pokazuje wydruk kontrolny."
)


class PanelXmlPit36(QGroupBox):
    """Grupa „Zeznanie PIT-36 XML”: rok, przycisk zapisu, wynik, ulgi i ich edycja."""

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        rok_domyslny: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Zeznanie PIT-36 XML", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self.ostatni_plik: ZeznaniePit36Xml | None = None

        self._selektor_rok = QSpinBox()
        self._selektor_rok.setRange(2020, 2100)
        self._selektor_rok.setValue(rok_domyslny)
        self._przycisk = QPushButton("Zapisz XML PIT-36 za rok")
        self._przycisk.setObjectName("pit36_xml_przycisk")

        uklad_rok = QHBoxLayout()
        uklad_rok.addWidget(QLabel("Rok:"))
        uklad_rok.addWidget(self._selektor_rok)
        uklad_rok.addWidget(self._przycisk)
        uklad_rok.addStretch()

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("pit36_xml_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sha256 = QLabel()
        self._sha256.setObjectName("pit36_xml_sha256")
        self._sha256.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("pit36_xml_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(160)
        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik XML PIT-36")

        # Ulgi: lista (tekst) i formularz dopisania oraz usunięcia wpisu.
        self._ulgi = QPlainTextEdit()
        self._ulgi.setObjectName("pit36_ulgi_lista")
        self._ulgi.setReadOnly(True)
        self._ulgi.setMinimumHeight(120)

        self._rodzaj = QComboBox()
        self._rodzaj.addItems(_RODZAJE_ULG)
        self._rodzaj.setObjectName("pit36_ulga_rodzaj")
        self._odlicza = QComboBox()
        self._odlicza.addItems(["podatnik", "malzonek"])
        self._rodzaj_darowizny = QComboBox()
        self._rodzaj_darowizny.addItems(_RODZAJE_DAROWIZN)
        self._pola: dict[str, QLineEdit] = {}
        siatka = QGridLayout()
        for wiersz, (klucz, etykieta) in enumerate(
            (
                ("imie", "Imię dziecka"),
                ("nazwisko", "Nazwisko dziecka"),
                ("data_urodzenia", "Data urodzenia (RRRR-MM-DD)"),
                ("pesel", "PESEL (opcjonalnie)"),
                ("miesiace", "Miesiące ulgi w roku"),
                ("data_wplaty", "Data wpłaty IKZE (RRRR-MM-DD)"),
                ("kwota", "Kwota IKZE / darowizny (zł)"),
                ("nazwa", "Nazwa obdarowanego"),
                ("identyfikator", "KRS albo NIP obdarowanego"),
                ("kraj", "Kraj (dwie litery)"),
                ("wydatki", "Wydatki na internet w roku (zł)"),
                ("rok_pierwszego", "Rok pierwszego odliczenia internetu"),
            )
        ):
            siatka.addWidget(QLabel(etykieta), wiersz, 0)
            pole = QLineEdit()
            pole.setObjectName(f"pit36_ulga_{klucz}")
            self._pola[klucz] = pole
            siatka.addWidget(pole, wiersz, 1)
        self._pola["kraj"].setText("PL")
        self._dodaj = QPushButton("Zapisz ulgę")
        self._dodaj.setObjectName("pit36_ulga_dodaj")
        self._id_wpisu = QSpinBox()
        self._id_wpisu.setRange(0, 1_000_000)
        self._id_wpisu.setObjectName("pit36_ulga_id")
        self._usun = QPushButton("Usuń wpis")
        self._usun.setObjectName("pit36_ulga_usun")
        self._komunikat_ulgi = QLabel()
        self._komunikat_ulgi.setObjectName("pit36_ulgi_komunikat")
        self._komunikat_ulgi.setWordWrap(True)

        uklad_ulgi = QVBoxLayout()
        uklad_ulgi.addWidget(QLabel("Ulgi za rok (wpisuje człowiek; brak wpisu to brak ulgi):"))
        uklad_ulgi.addWidget(self._ulgi)
        uklad_ulgi.addLayout(siatka)
        uklad_dodaj = QHBoxLayout()
        uklad_dodaj.addWidget(QLabel("Rodzaj:"))
        uklad_dodaj.addWidget(self._rodzaj)
        uklad_dodaj.addWidget(QLabel("Odlicza:"))
        uklad_dodaj.addWidget(self._odlicza)
        uklad_dodaj.addWidget(QLabel("Rodzaj darowizny:"))
        uklad_dodaj.addWidget(self._rodzaj_darowizny)
        uklad_dodaj.addWidget(self._dodaj)
        uklad_dodaj.addStretch()
        uklad_ulgi.addLayout(uklad_dodaj)
        uklad_usun = QHBoxLayout()
        uklad_usun.addWidget(QLabel("Numer wpisu (id z listy):"))
        uklad_usun.addWidget(self._id_wpisu)
        uklad_usun.addWidget(self._usun)
        uklad_usun.addStretch()
        uklad_ulgi.addLayout(uklad_usun)
        uklad_ulgi.addWidget(self._komunikat_ulgi)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_rok)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._sha256)
        uklad.addWidget(self._wydruk)
        uklad.addLayout(uklad_ulgi)
        self._pokaz_wynik(False)

        self._przycisk.clicked.connect(self._zapisz_plik)
        self._dodaj.clicked.connect(self._dodaj_ulge)
        self._usun.clicked.connect(self._usun_ulge)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in (_POL_ZEZNANIE, _POL_ULGI, _POL_ULGA_DODAJ, _POL_ULGA_USUN):
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        self._odswiez_ulgi()

    def wyczysc(self) -> None:
        """Czyści wynik i ulgi przy przełączeniu podmiotu lub zmianie danych w tle."""
        self.ostatni_plik = None
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._sha256.clear()
        self._wydruk.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(True)
        self._ulgi.clear()
        self._komunikat_ulgi.clear()

    def _pokaz_wynik(self, widoczny: bool) -> None:
        self._sha256.setVisible(widoczny)
        self._wydruk.setVisible(widoczny)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _zapisz_plik(self) -> None:
        rok = self._selektor_rok.value()
        self._przycisk.setEnabled(False)
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZEZNANIE,
            polecenia.zapisz_xml_pit36,
            rok,
            opis=f"Zeznanie PIT-36 XML za {rok}",
        )

    def _dodaj_ulge(self) -> None:
        rok = self._selektor_rok.value()
        rodzaj = self._rodzaj.currentText()
        p = {klucz: pole.text().strip() for klucz, pole in self._pola.items()}
        self._dodaj.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ULGA_DODAJ,
            polecenia.dodaj_ulge_pit36,
            rok,
            rodzaj,
            imie=p["imie"],
            nazwisko=p["nazwisko"],
            data_urodzenia=p["data_urodzenia"],
            pesel=p["pesel"],
            miesiace=p["miesiace"],
            odlicza=self._odlicza.currentText(),
            data_wplaty=p["data_wplaty"],
            kwota=p["kwota"],
            rodzaj_darowizny=self._rodzaj_darowizny.currentText(),
            nazwa=p["nazwa"],
            identyfikator=p["identyfikator"],
            kraj=p["kraj"],
            wydatki=p["wydatki"],
            rok_pierwszego=p["rok_pierwszego"],
            opis=f"Ulga PIT-36 ({rodzaj}) za {rok}",
        )

    def _usun_ulge(self) -> None:
        rok = self._selektor_rok.value()
        rodzaj = self._rodzaj.currentText()
        numer = self._id_wpisu.value() or None
        self._usun.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ULGA_USUN,
            polecenia.usun_ulge_pit36,
            rok,
            rodzaj,
            numer,
            opis=f"Usunięcie ulgi PIT-36 ({rodzaj}) za {rok}",
        )

    def _odswiez_ulgi(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_ULGI,
            polecenia.pokaz_ulgi_pit36,
            self._selektor_rok.value(),
            opis="Odczyt ulg PIT-36",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia == _POL_ZEZNANIE:
            self._zeznanie_gotowe(id_polecenia, wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ULGI:
            self._ulgi_gotowe(id_polecenia, wynik)  # type: ignore[arg-type]
        elif id_polecenia in (_POL_ULGA_DODAJ, _POL_ULGA_USUN):
            if not self._kontekst.przyjmij(id_polecenia):
                return
            self._dodaj.setEnabled(True)
            self._usun.setEnabled(True)
            self._komunikat_ulgi.setText("Zapisano." if id_polecenia == _POL_ULGA_DODAJ else "Usunięto.")
            self._odswiez_ulgi()

    def _zeznanie_gotowe(self, id_polecenia: str, wynik: ZeznaniePit36Xml) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self.ostatni_plik = wynik
        self._komunikat.setText("Plik zapisany i zwalidowany schematem XSD. Sprawdź wydruk kontrolny poniżej.")
        plik = opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny)
        self._sha256.setText(f"Plik: {plik}  SHA-256: {wynik.sha256}")
        self._otworz_plik.ustaw_plik(wynik.sciezka)
        self._wydruk.setPlainText(polecenia.wydruk_kontrolny_xml_pit36(wynik))
        self._pokaz_wynik(True)

    def _ulgi_gotowe(self, id_polecenia: str, ulgi: UlgiZeznania) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        linie = [f"Dzieci do ulgi na dzieci: {len(ulgi.dzieci)}"]
        linie += [
            f"  id={d.id} {d.imie} {d.nazwisko}, ur. {d.data_urodzenia.isoformat()}, "
            f"miesięcy {d.miesiace}, odlicza: {d.odlicza}"
            for d in ulgi.dzieci
        ]
        linie.append(f"Wpłaty na IKZE: {len(ulgi.ikze)}")
        linie += [f"  id={w.id} {w.data_wplaty.isoformat()} {w.kwota} zł" for w in ulgi.ikze]
        linie.append(f"Darowizny: {len(ulgi.darowizny)}")
        linie += [
            f"  id={dar.id} {dar.rodzaj}, {dar.nazwa_obdarowanego}, {dar.identyfikator}, {dar.kraj}, {dar.kwota} zł"
            for dar in ulgi.darowizny
        ]
        if ulgi.internet is None:
            linie.append("Internet: brak")
        else:
            linie.append(
                f"Internet: wydatki {ulgi.internet.wydatki} zł, rok pierwszego odliczenia "
                f"{ulgi.internet.rok_pierwszego_odliczenia}"
            )
        self._ulgi.setPlainText("\n".join(linie))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self._dodaj.setEnabled(True)
        self._usun.setEnabled(True)
        self.ostatni_plik = None
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        if id_polecenia == _POL_ZEZNANIE:
            self._komunikat.setText(f"Plik XML nie powstał. {wyjatek}{notatki}")
            self._sha256.clear()
            self._wydruk.clear()
            self._pokaz_wynik(False)
        else:
            self._komunikat_ulgi.setText(f"Nie zapisano. {wyjatek}{notatki}")
        pokaz_blad_domenowy(self, wyjatek)
