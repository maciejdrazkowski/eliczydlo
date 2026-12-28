"""Panel „Plik DRA (KEDU) za miesiąc” na ekranie Podatki.

Przycisk „Pokaż DRA” woła `polecenia.podglad_dra_kedu` na wątku roboczym, bez zapisu pliku.
Dopiero po podglądzie „Zapisz plik” woła `polecenia.zapisz_dra_kedu` z SHA-256 tego podglądu, więc zapis
odmawia, gdy dane się zmieniły. Okno niczego nie liczy i nie składa
XML: pokazuje wynik usługi, czyli ścieżkę zapisanego pliku, jego SHA-256 i
wydruk kontrolny (`polecenia.wydruk_kontrolny_dra_kedu`, ten sam tekst co w
konsoli: kod tytułu, podstawa, składki; bez PESEL-u i nazwiska). Odmowa
(inny kod tytułu, okres bez reguł, brak danych płatnika) wraca wyjątkiem
domenowym: router błędów pokazuje jedno okno, a panel zostawia ten sam
komunikat pod przyciskiem.

Drugi przycisk, „Odnotuj złożenie…”, jest czynny tylko przy pliku z tego
panelu: woła `polecenia.odnotuj_zlozenie_dra_kedu` (odpowiednik `zlozenia
dodaj --plik-zlozony`) ze skrótem z wydruku, więc plik zapisany od tego
czasu na nowo to odmowa bez wpisu.

Panel ma własną powłokę (`PowlokaEkranu`) i sam czyści się przy
przełączeniu podmiotu, jak `dialogi_pit36l_xml.PanelXmlPit36l`."""

from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.zus import PlikDraKedu, PlikDraRcaKedu

_POL_DRA_KEDU = "zus_dra_kedu"
_POL_DRA_PODGLAD = "zus_dra_kedu_podglad"
_POL_DRA_ODNOTUJ = "zus_dra_kedu_odnotuj"

_ZDANIE_PUSTE = (
    "Najpierw pokazujesz DRA za wybrany miesiąc: program liczy kwoty i niczego nie zapisuje. "
    "Plik KEDU 5.7 zapisujesz z pokazanego wydruku."
)


class PanelDraKedu(QGroupBox):
    """Grupa „Plik DRA (KEDU 5.7)” z polem miesiąca, przyciskiem, komunikatem
    (sukces albo odmowa), ścieżką, SHA-256, wydrukiem i odnotowaniem złożenia."""

    def __init__(
        self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None, okres: str | None = None
    ) -> None:
        super().__init__("Plik DRA (KEDU 5.7) do ePłatnika", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self.ostatni_plik: PlikDraKedu | PlikDraRcaKedu | None = None
        self._okres_pliku = ""

        self._pole_okres = QLineEdit(
            okres if okres is not None else QDate.currentDate().addMonths(-1).toString("yyyy-MM")
        )
        self._pole_okres.setObjectName("dra_kedu_okres")
        self._pole_okres.setToolTip("Miesiąc deklaracji w formacie RRRR-MM.")
        self._przycisk = QPushButton("Pokaż DRA za miesiąc")
        self._przycisk.setObjectName("dra_kedu_przycisk")
        self._przycisk_zapisu = QPushButton("Zapisz plik KEDU")
        self._przycisk_zapisu.setObjectName("dra_kedu_zapisz")
        self._przycisk_zapisu.setEnabled(False)
        self._wysylany: tuple[str, bool, str] = ("", False, "")
        self._podglad_sha256 = ""
        self._korekta = QCheckBox("korekta złożonej DRA (numer następny)")
        self._korekta.setObjectName("dra_kedu_korekta")
        self._korekta.setToolTip(
            "Zaznacz, gdy DRA za ten miesiąc jest już złożona, a dane się zmieniły: plik dostanie numer o jeden wyższy."
        )

        self._pole_stanowisk = QLineEdit()
        self._pole_stanowisk.setObjectName("dra_kedu_stanowiska_fep")
        self._pole_stanowisk.setToolTip(
            "VIII.02: liczba stanowisk w szczególnych warunkach. Wymagana, gdy są pracownicy z FEP; pusta, gdy nie ma."
        )

        uklad_akcji = QHBoxLayout()
        uklad_akcji.addWidget(QLabel("Miesiąc (RRRR-MM):"))
        uklad_akcji.addWidget(self._pole_okres)
        uklad_akcji.addWidget(QLabel("Stanowiska FEP (VIII.02):"))
        uklad_akcji.addWidget(self._pole_stanowisk)
        uklad_akcji.addWidget(self._korekta)
        uklad_akcji.addWidget(self._przycisk)
        uklad_akcji.addWidget(self._przycisk_zapisu)
        uklad_akcji.addStretch()

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("dra_kedu_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._sciezka = QLabel()
        self._sciezka.setObjectName("dra_kedu_sciezka")
        self._sciezka.setWordWrap(True)
        self._sciezka.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sha256 = QLabel()
        self._sha256.setObjectName("dra_kedu_sha256")
        self._sha256.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("dra_kedu_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(160)

        self._zdanie_importu = QLabel(polecenia.ZDANIE_IMPORT_DRA_KEDU)
        self._zdanie_importu.setObjectName("dra_kedu_import_wlasciciela")
        self._zdanie_importu.setWordWrap(True)

        self._pole_zlozono = QLineEdit()
        self._pole_zlozono.setObjectName("dra_kedu_zlozono")
        self._pole_zlozono.setPlaceholderText("RRRR-MM-DD, wymagane")
        self._pole_zlozono.setToolTip("Data złożenia (RRRR-MM-DD). Wpisuje ją użytkownik, program jej nie podpowiada.")
        self._pole_identyfikator = QLineEdit()
        self._pole_identyfikator.setObjectName("dra_kedu_identyfikator")
        self._pole_identyfikator.setPlaceholderText("identyfikator (opcjonalnie)")
        self._przycisk_odnotuj = QPushButton("Odnotuj złożenie tego pliku")
        self._przycisk_odnotuj.setObjectName("dra_kedu_odnotuj")
        self._przycisk_odnotuj.setEnabled(False)
        self._wynik_odnotowania = QLabel()
        self._wynik_odnotowania.setObjectName("dra_kedu_wynik_odnotowania")
        self._wynik_odnotowania.setWordWrap(True)

        self._pasek_odnotowania = QWidget()
        uklad_odnotowania = QHBoxLayout(self._pasek_odnotowania)
        uklad_odnotowania.setContentsMargins(0, 0, 0, 0)
        uklad_odnotowania.addWidget(QLabel("Złożono:"))
        uklad_odnotowania.addWidget(self._pole_zlozono)
        uklad_odnotowania.addWidget(self._pole_identyfikator)
        uklad_odnotowania.addWidget(self._przycisk_odnotuj)
        uklad_odnotowania.addStretch()

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik DRA KEDU")
        self._otworz_plik.setObjectName("dra_kedu_otworz_plik")

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_akcji)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._zdanie_importu)
        uklad.addWidget(self._sciezka)
        uklad.addWidget(self._sha256)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wydruk)
        uklad.addWidget(self._pasek_odnotowania)
        uklad.addWidget(self._wynik_odnotowania)
        self._pokaz_wynik(False)

        self._przycisk.clicked.connect(self._pokaz_plik)
        self._przycisk_zapisu.clicked.connect(self._zapisz_plik)
        self._pole_okres.textChanged.connect(self._pola_zmienione)
        self._pole_stanowisk.textChanged.connect(self._pola_zmienione)
        self._korekta.toggled.connect(self._pola_zmienione)
        self._przycisk_odnotuj.clicked.connect(self._odnotuj)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_DRA_PODGLAD, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DRA_KEDU, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DRA_ODNOTUJ, self._blad_odnotowania)

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc ekranu wchodzi do pola deklaracji. Nic nie czyta."""
        self._pole_okres.setText(okres)

    def wyczysc(self) -> None:
        """Stan jak tuż po zbudowaniu — też po przełączeniu podmiotu."""
        self.ostatni_plik = None
        self._okres_pliku = ""
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._sciezka.clear()
        self._sha256.clear()
        self._wydruk.clear()
        self._wynik_odnotowania.clear()
        self._pole_zlozono.clear()
        self._pole_identyfikator.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(True)
        self._przycisk_zapisu.setEnabled(False)
        self._wysylany = ("", False, "")
        self._podglad_sha256 = ""

    def _pokaz_wynik(self, widoczny: bool) -> None:
        self._sciezka.setVisible(widoczny)
        self._sha256.setVisible(widoczny)
        self._wydruk.setVisible(widoczny)
        self._pasek_odnotowania.setVisible(widoczny)
        self._przycisk_odnotuj.setEnabled(widoczny and self.ostatni_plik is not None)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _biezace(self) -> tuple[str, bool, str]:
        """Miesiąc, korekta i VIII.02 z formularza w tej chwili."""
        return self._pole_okres.text().strip(), self._korekta.isChecked(), self._pole_stanowisk.text().strip()

    def _pola_zmienione(self) -> None:
        """Zmiana miesiąca, korekty albo VIII.02 po podglądzie unieważnia go: zapis idzie tylko z tym, co pokazano."""
        if not self._przycisk_zapisu.isEnabled():
            return
        self._przycisk_zapisu.setEnabled(False)
        self._podglad_sha256 = ""
        self._komunikat.setText("Zmieniono pola po podglądzie. Pokaż DRA jeszcze raz, żeby zapisać plik.")

    def _pokaz_plik(self) -> None:
        okres, korekta, stanowiska = self._biezace()
        self._wysylany = (okres, korekta, stanowiska)
        self._przycisk.setEnabled(False)
        self._przycisk_zapisu.setEnabled(False)
        self._podglad_sha256 = ""
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self._przycisk_odnotuj.setEnabled(False)
        self._wynik_odnotowania.clear()
        # Data i identyfikator dotyczą jednego pliku: nie przechodzą do następnego.
        self._pole_zlozono.clear()
        self._pole_identyfikator.clear()
        self._kontekst.wyslij(
            self._watek,
            _POL_DRA_PODGLAD,
            polecenia.podglad_dra_kedu,
            okres,
            opis=f"Podgląd DRA KEDU za {okres}",
            korekta=korekta,
            stanowiska_fep_tekst=stanowiska,
        )

    def _zapisz_plik(self) -> None:
        self._przycisk.setEnabled(False)
        self._przycisk_zapisu.setEnabled(False)
        okres, korekta, stanowiska = self._wysylany
        sha256 = self._podglad_sha256
        self._podglad_sha256 = ""
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self._przycisk_odnotuj.setEnabled(False)
        self._wynik_odnotowania.clear()
        # Data i identyfikator dotyczą jednego pliku: nie przechodzą do następnego.
        self._pole_zlozono.clear()
        self._pole_identyfikator.clear()
        self._kontekst.wyslij(
            self._watek,
            _POL_DRA_KEDU,
            polecenia.zapisz_dra_kedu,
            okres,
            opis=f"Plik DRA KEDU za {okres}",
            korekta=korekta,
            stanowiska_fep_tekst=stanowiska,
            oczekiwany_sha256=sha256,
        )

    def _odnotuj(self) -> None:
        if self.ostatni_plik is None:
            return
        self._przycisk_odnotuj.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_DRA_ODNOTUJ,
            polecenia.odnotuj_zlozenie_dra_kedu,
            self._okres_pliku,
            opis=f"Odnotowanie złożenia DRA za {self._okres_pliku}",
            zlozono=self._pole_zlozono.text().strip(),
            identyfikator=self._pole_identyfikator.text().strip() or None,
            oczekiwany_sha256=self.ostatni_plik.sha256,
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in (_POL_DRA_KEDU, _POL_DRA_PODGLAD, _POL_DRA_ODNOTUJ):
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DRA_PODGLAD:
            assert isinstance(wynik, (PlikDraKedu, PlikDraRcaKedu))
            self._przycisk.setEnabled(True)
            self._podglad_sha256 = wynik.sha256
            self._przycisk_zapisu.setEnabled(self._biezace() == self._wysylany)
            self._komunikat.setText(
                "Podgląd nie zapisuje pliku. Sprawdź wydruk; „Zapisz plik” zapisze dokładnie to, co widać."
            )
            self._sciezka.clear()
            self._sha256.setText(f"SHA-256 podglądu: {wynik.sha256}")
            self._wydruk.setPlainText(polecenia.wydruk_kontrolny_dra_kedu(wynik, zapisano=False))
            self._pokaz_wynik(True)
            self._pasek_odnotowania.setVisible(False)
            return
        if id_polecenia == _POL_DRA_ODNOTUJ:
            self._wynik_odnotowania.setText(
                f"Odnotowano złożenie ZUS DRA za {self._okres_pliku} (wpis #{wynik} w rejestrze złożeń)."
            )
            return
        assert isinstance(wynik, (PlikDraKedu, PlikDraRcaKedu))
        self._przycisk.setEnabled(True)
        self._przycisk_zapisu.setEnabled(False)
        self.ostatni_plik = wynik
        self._okres_pliku = wynik.okres
        self._komunikat.setText(
            "Plik zapisany i zwalidowany schematem XSD KEDU 5.7. Sprawdź wydruk kontrolny poniżej."
        )
        plik = opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny)
        self._sciezka.setText(f"Plik: {plik}")
        self._otworz_plik.ustaw_plik(wynik.sciezka)
        self._sha256.setText(f"SHA-256: {wynik.sha256}")
        self._wydruk.setPlainText(polecenia.wydruk_kontrolny_dra_kedu(wynik))
        self._pokaz_wynik(True)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self._przycisk_zapisu.setEnabled(False)
        self._podglad_sha256 = ""
        self.ostatni_plik = None
        self._okres_pliku = ""
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        self._komunikat.setText(f"Plik DRA nie powstał. {wyjatek}{notatki}")
        self._sciezka.clear()
        self._sha256.clear()
        self._wydruk.clear()
        self._pokaz_wynik(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_odnotowania(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_odnotuj.setEnabled(self.ostatni_plik is not None)
        self._wynik_odnotowania.setText(f"Wpis nie powstał. {wyjatek}")
        pokaz_blad_domenowy(self, wyjatek)
