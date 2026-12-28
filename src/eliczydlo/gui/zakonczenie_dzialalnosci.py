"""Zakończenie działalności na ekranie Remanenty: data, spis z natury na ten dzień
ze stawką VAT i wykaz składników majątku (art. 24 ust. 3a ustawy o PIT).

Każdy przycisk woła tę samą funkcję co `python -m eliczydlo dzialalnosc ...` i strona
(`klienci.polecenia`). Okno niczego nie liczy: pozycje spisu idą jako tekst
`NAZWA:ILOSC:JM:CENA:STAWKA_VAT:ZBIOR`, który parsuje usługa, a kwoty wracają gotowe do pokazania.
Data zakończenia trafia do dziennika, a config.toml zmienia człowiek, więc okno pokazuje
blok do wklejenia zamiast go zapisywać."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import pokaz_blad_domenowy
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.uklady import napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.kpir.srodki_trwale import WierszWykazu
from eliczydlo.uslugi.przeksztalcenie import StanPrzeksztalcenia, WynikKorekty, WynikPrzeksztalcenia
from eliczydlo.uslugi.zakonczenie import StanZakonczenia, WykazZakonczenia, WynikSpisu, WynikZakonczenia

_POL_STAN = "zakonczenie_stan"
_POL_ZAPISZ_ZAKONCZENIE = "zakonczenie_zapisz"
_POL_ZAPISZ_SPIS = "zakonczenie_zapisz_spis"
_POL_WYKAZ = "zakonczenie_wykaz"
_IDY = (_POL_STAN, _POL_ZAPISZ_ZAKONCZENIE, _POL_ZAPISZ_SPIS, _POL_WYKAZ)

_POL_PRZ_STAN = "przeksztalcenie_stan"
_POL_PRZ_ZAPISZ = "przeksztalcenie_zapisz"
_POL_PRZ_SPIS = "przeksztalcenie_spis"
_POL_PRZ_WYKAZ = "przeksztalcenie_wykaz"
_POL_PRZ_KOREKTA = "przeksztalcenie_korekta"
_IDY_PRZ = (_POL_PRZ_STAN, _POL_PRZ_ZAPISZ, _POL_PRZ_SPIS, _POL_PRZ_WYKAZ, _POL_PRZ_KOREKTA)

_PODPOWIEDZ_SPISU = (
    "Jedna pozycja w wierszu: NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA:STAWKA_VAT:ZBIOR, stawka 23, 8, 5, 0 albo zw "
    "(a - gdy składnik nie ma VAT), zbiór remanent, spis_vat albo oba. Nazwa nie może zawierać dwukropka."
)


class _DialogDaty(QDialog):
    """Dzień, którego dotyczy zapis (koniec działalności albo wpis do KRS). Data bez zgody na zapis
    nic nie zmienia."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        etykieta: str = "Ostatni dzień działalności (włącznie):",
        tytul: str = "Zakończenie działalności",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel(etykieta))
        # Pole startuje puste: dzień zakończenia wybiera właściciel, a dzisiejsza data byłaby zgadywaniem (reguła 5).
        self._data = PoleDatyBezWartosciPoczatkowej(self)
        self._data.setDisplayFormat("yyyy-MM-dd")
        uklad.addWidget(self._data)
        uklad.addWidget(
            napis_zawijany(
                "Zapis trafia do dziennika zdarzeń. Blok do config.toml pokaże się po zapisie; "
                "wklejenie go do configu zostaje po stronie właściciela."
            )
        )
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def accept(self) -> None:
        """Bez wybranej daty dialog zostaje otwarty i nic nie idzie do dziennika."""
        if self._data.wartosc() is None:
            QMessageBox.warning(self, "Brak daty", "Nie wybrano daty. Wybierz ją w polu, zanim zapiszesz.")
            return
        super().accept()

    def data(self) -> date:
        wybrana = self._data.wartosc()
        assert wybrana is not None
        return wybrana


class _DialogSpisu(QDialog):
    """Pozycje spisu z natury na dzień zakończenia (albo wpisu) albo jawny spis bez towarów."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        tytul: str = "Spis z natury na dzień zakończenia",
        poprzednie: tuple[tuple[str, ...], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        uklad = QVBoxLayout(self)
        uklad.addWidget(napis_zawijany(_PODPOWIEDZ_SPISU))
        self._pozycje = QPlainTextEdit()
        # Po odmowie usługi tekst wraca, zanim użytkownik poprawi jedną pozycję (C120#4). Spis z natury
        # przepisany od zera to 80 wierszy do ponownego wpisania.
        if poprzednie is not None:
            self._pozycje.setPlainText("\n".join(poprzednie[0]))
        uklad.addWidget(self._pozycje)
        self._pusty = QCheckBox("Spis wykonany, nic nie było do wymienienia (wartość 0,00 zł)")
        self._pusty.setChecked(poprzednie is not None and poprzednie[1])
        uklad.addWidget(self._pusty)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

    def wiersze(self) -> tuple[str, ...]:
        return tuple(linia.strip() for linia in self._pozycje.toPlainText().splitlines() if linia.strip())

    def spis_pusty(self) -> bool:
        return self._pusty.isChecked()


class SekcjaZakonczenia(QGroupBox):
    """Blok „Zakończenie działalności” pod remanentami. Stan (data z configu i skutki) czyta się
    przy każdym odświeżeniu ekranu; przyciski zapisu są dostępne tylko tam, gdzie mają sens."""

    def __init__(self, kontekst, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__("Zakończenie działalności", parent)
        self._kontekst = kontekst
        self._watek = watek
        self._stan: StanZakonczenia | None = None
        #: Ostatni spis wysłany do usługi, zanim został przyjęty: po odmowie wraca do dialogu (C120#4).
        self._spis_w_toku: tuple[tuple[str, ...], bool] | None = None

        uklad = QVBoxLayout(self)
        # Stan zakończenia czyta serwer (`pobierz_stan_zakonczenia`). Bez połączenia to banner tej sekcji, nie okno błędu,
        # tak jak w sekcji przekształcenia; ekran Remanenty odświeża ją przy każdym pokazaniu.
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad oknem, potem odśwież ten ekran.",
            parent=self,
        )
        uklad.addWidget(self._banner_polaczenia)
        self._opis = QLabel("Wczytywanie stanu zakończenia…")
        self._opis.setWordWrap(True)
        uklad.addWidget(self._opis)

        wiersz = QHBoxLayout()
        self._przycisk_zapisz = QPushButton("Zapisz zakończenie…")
        self._przycisk_spis = QPushButton("Spis na dzień zakończenia…")
        self._przycisk_wykaz = QPushButton("Wykaz składników…")
        for przycisk in (self._przycisk_zapisz, self._przycisk_spis, self._przycisk_wykaz):
            wiersz.addWidget(przycisk)
        wiersz.addStretch(1)
        uklad.addLayout(wiersz)

        self._przycisk_zapisz.clicked.connect(self._zapisz_zakonczenie)
        self._przycisk_spis.clicked.connect(self._zapisz_spis)
        self._przycisk_wykaz.clicked.connect(self._pokaz_wykaz)

        for id_polecenia in _IDY:
            watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        self._ustaw_przyciski(zajety=True)

    # --- stan i blokady ---

    def odswiez(self) -> None:
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_stan_zakonczenia, opis="Stan zakończenia.")

    def _ustaw_przyciski(self, zajety: bool) -> None:
        stan = self._stan
        ma_date = stan is not None and stan.data_zakonczenia is not None
        gotowe = not zajety and stan is not None
        spolka_cywilna = stan is not None and stan.spolka_cywilna
        self._przycisk_zapisz.setEnabled(gotowe and not ma_date and not spolka_cywilna)
        if ma_date:
            podpowiedz_zapisu = "Data jest już w configu: zmiana wymaga ręcznej edycji config.toml."
        elif spolka_cywilna:
            podpowiedz_zapisu = (
                "Spółka cywilna nie płaci PIT, więc zakończenia nie zapisuje program. "
                "Datę wpisz do config.toml w sekcji [dzialalnosc] (data_zakonczenia)."
            )
        else:
            podpowiedz_zapisu = ""
        self._przycisk_zapisz.setToolTip(podpowiedz_zapisu)
        self._przycisk_spis.setEnabled(gotowe and ma_date)
        self._przycisk_spis.setToolTip("" if ma_date else "Najpierw zapisz datę zakończenia.")
        # Wykaz (art. 24 ust. 3a ustawy o PIT) dotyczy JDG i spółki cywilnej; spisu to nie dotyczy.
        wykaz_dotyczy = stan is not None and stan.wykaz_dotyczy
        self._przycisk_wykaz.setEnabled(gotowe and ma_date and wykaz_dotyczy)
        if not ma_date:
            tekst_wykazu = "Wykaz liczy się na dzień zakończenia."
        elif not wykaz_dotyczy:
            tekst_wykazu = "Wykaz składników dotyczy JDG i spółki cywilnej (art. 24 ust. 3a ustawy o PIT)."
        else:
            tekst_wykazu = ""
        self._przycisk_wykaz.setToolTip(tekst_wykazu)

    def _pokaz_stan(self, stan: StanZakonczenia) -> None:
        self._stan = stan
        self._banner_polaczenia.hide()
        if stan.data_zakonczenia is None:
            self._opis.setText(
                "Działalność trwa: w configu nie ma daty zakończenia. Zapisz ją, a program poda blok do "
                "wklejenia do config.toml."
            )
        else:
            zdania = "<br>".join(stan.konsekwencje)
            self._opis.setText(
                f"Działalność kończy się {stan.data_zakonczenia.isoformat()}. Z tej daty wynika:<br>{zdania}"
            )
        self._ustaw_przyciski(zajety=False)

    # --- akcje ---

    def _zapisz_zakonczenie(self) -> None:
        dialog = _DialogDaty(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        koniec = dialog.data()
        odpowiedz = QMessageBox.question(
            self,
            "Zapisać zakończenie działalności?",
            f"Zapisać {koniec.isoformat()} jako ostatni dzień działalności? Zapis idzie do dziennika "
            "zdarzeń i nie cofa się przyciskiem.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_ZAKONCZENIE,
            polecenia.zapisz_zakonczenie_dzialalnosci,
            koniec,
            opis=f"Zakończenie działalności {koniec.isoformat()}.",
        )

    def _zapisz_spis(self) -> None:
        dialog = _DialogSpisu(self, poprzednie=self._spis_w_toku)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wiersze = dialog.wiersze()
        pusty = dialog.spis_pusty()
        self._spis_w_toku = (wiersze, pusty)
        try:
            sumy = _sumy_spisu_tekst(wiersze, pusty)
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zapisać spis na dzień zakończenia?",
            f"Zapisać spis z natury ({len(wiersze)} pozycji"
            + (", spis bez towarów" if pusty else "")
            + f"), {sumy}? Remanent końcowy zapisuje się nieodwracalnie.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_SPIS,
            polecenia.zapisz_spis_zakonczenia,
            wiersze,
            spis_pusty=pusty,
            opis="Spis z natury na dzień zakończenia.",
        )

    def _pokaz_wykaz(self) -> None:
        kwota: str | None = None
        if self._stan is not None and self._stan.wymaga_kwoty_wspolnikom:
            # Program nie zna wypłaty wspólnikom, więc pyta o nią wprost; pusta odpowiedź odmawia z komunikatem.
            tekst, zatwierdzono = QInputDialog.getText(
                self,
                "Wykaz składników",
                "Środki pieniężne wypłacone wspólnikom na dzień zakończenia, w zł (art. 24 ust. 3a ustawy o PIT):",
            )
            if not zatwierdzono:
                return
            kwota = tekst
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYKAZ,
            polecenia.pobierz_wykaz_zakonczenia,
            opis="Wykaz składników majątku na dzień zakończenia.",
            wyplacone_wspolnikom=kwota,
        )

    # --- wyniki ---

    def obsluguje(self, id_polecenia: object) -> bool:
        return id_polecenia in _IDY

    def wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        """Wołane przez ekran Remanenty dla własnych identyfikatorów: `przyjmij` zużywa kolejkę
        rewizji, więc jedną odpowiedź odbiera dokładnie jeden właściciel."""
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STAN:
            assert isinstance(wynik, StanZakonczenia)
            self._pokaz_stan(wynik)
            return
        if id_polecenia == _POL_ZAPISZ_ZAKONCZENIE:
            assert isinstance(wynik, WynikZakonczenia)
            QMessageBox.information(
                self,
                "Zakończenie zapisane",
                "Zakończenie zapisane w dzienniku zdarzeń.\n\n"
                f"Wklej do config.toml w sekcji [dzialalnosc]:\n{wynik.do_recznego_wklejenia}\n\n"
                + "\n".join(wynik.konsekwencje),
            )
        elif id_polecenia == _POL_ZAPISZ_SPIS:
            assert isinstance(wynik, WynikSpisu)
            self._spis_w_toku = None
            QMessageBox.information(
                self,
                "Spis zapisany",
                f"Spis z natury na {wynik.dzien.isoformat()} zapisany.\n"
                f"Wartość: {formatuj_kwote(wynik.wartosc)} zł. "
                f"Podatek należny VAT: {formatuj_kwote(wynik.podatek_vat)} zł.",
            )
        elif id_polecenia == _POL_WYKAZ:
            assert isinstance(wynik, WykazZakonczenia)
            QMessageBox.information(
                self, "Wykaz składników", _tekst_wykazu(wynik.skladniki, wynik.wyplacone_wspolnikom_zl)
            )
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_stan_zakonczenia, opis="Stan zakończenia.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Odczyt stanu bez połączenia nie jest czynnością użytkownika: sekcja mówi o tym sama, bez okna błędu.
        if id_polecenia == _POL_STAN and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            self._stan = None
            self._opis.setText("Stan zakończenia jest na serwerze, a okno pracuje bez połączenia.")
            self._ustaw_przyciski(zajety=False)
            return
        self._ustaw_przyciski(zajety=False)
        pokaz_blad_domenowy(self, wyjatek)


class SekcjaPrzeksztalcenia(QGroupBox):
    """Blok „Przekształcenie w spółkę”: na Remanentach (baza JDG) i na Skrzynce (baza spółki).
    Stan (data wpisu do KRS z bazy i skutki) czyta się przy każdym odświeżeniu. Wykaz i spis są
    tylko w bazie JDG, bo tam je liczy usługa. `miejsce` odróżnia zlecenia obu ekranów."""

    #: Wpis zapisany w bazie. Ekran, w którym siedzi sekcja, przelicza wtedy swoje dane, bo sekcja
    #: nie wie, co jeszcze pokazuje ten ekran.
    zapisano = Signal()

    def __init__(
        self, kontekst, watek: WatekBazy, parent: QWidget | None = None, *, miejsce: str
    ) -> None:
        super().__init__("Przekształcenie w spółkę", parent)
        self._kontekst = kontekst
        self._watek = watek
        self._miejsce = miejsce
        self._stan: StanPrzeksztalcenia | None = None
        #: Ostatni spis wysłany do usługi, zanim został przyjęty: po odmowie wraca do dialogu, tak jak w `SekcjaZakonczenia`.
        self._spis_w_toku: tuple[tuple[str, ...], bool] | None = None

        uklad = QVBoxLayout(self)
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad oknem, potem odśwież ten ekran.",
            parent=self,
        )
        uklad.addWidget(self._banner_polaczenia)
        self._opis = QLabel("Wczytywanie stanu przekształcenia…")
        self._opis.setWordWrap(True)
        uklad.addWidget(self._opis)

        wiersz = QHBoxLayout()
        self._przycisk_zapisz = QPushButton("Zapisz wpis do KRS…")
        self._przycisk_wykaz = QPushButton("Wykaz składników…")
        self._przycisk_spis = QPushButton("Spis na dzień wpisu…")
        self._przycisk_korekta = QPushButton("Popraw datę wpisu…")
        for przycisk in (
            self._przycisk_zapisz,
            self._przycisk_wykaz,
            self._przycisk_spis,
            self._przycisk_korekta,
        ):
            wiersz.addWidget(przycisk)
        wiersz.addStretch(1)
        uklad.addLayout(wiersz)

        self._przycisk_zapisz.clicked.connect(self._zapisz_wpis)
        self._przycisk_wykaz.clicked.connect(self._pokaz_wykaz)
        self._przycisk_spis.clicked.connect(self._zapisz_spis)
        self._przycisk_korekta.clicked.connect(self._korekta_wpisu)

        self._idy = tuple(self._id(pole) for pole in _IDY_PRZ)
        for id_polecenia in self._idy:
            watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        self._ustaw_przyciski(zajety=True)

    def _id(self, pole: str) -> tuple[str, str]:
        """Identyfikator zlecenia tej sekcji. Router przyjmuje jednego właściciela na `id`, a każdy
        ekran ma własną sekcję."""
        return (self._miejsce, pole)

    # --- stan i blokady ---

    def odswiez(self) -> None:
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(self._watek, self._id(_POL_PRZ_STAN), polecenia.pobierz_stan_przeksztalcenia, opis="Stan przekształcenia.")

    def _ustaw_przyciski(self, zajety: bool) -> None:
        stan = self._stan
        gotowe = not zajety and stan is not None
        ma_wpis = stan is not None and stan.data_wpisu is not None
        jdg_z_wpisem = gotowe and ma_wpis and bool(stan is not None and stan.jdg)
        self._przycisk_zapisz.setEnabled(gotowe and not ma_wpis)
        self._przycisk_zapisz.setToolTip(
            "Wpis jest już w bazie. Druga data to decyzja, której program nie podejmuje." if ma_wpis else ""
        )
        self._przycisk_korekta.setEnabled(gotowe and ma_wpis)
        self._przycisk_wykaz.setEnabled(jdg_z_wpisem)
        self._przycisk_wykaz.setToolTip("" if jdg_z_wpisem else "Wykaz liczy się w bazie JDG, na dzień wpisu.")
        self._przycisk_spis.setEnabled(jdg_z_wpisem)
        self._przycisk_spis.setToolTip("" if jdg_z_wpisem else "Spis liczy się w bazie JDG, na dzień wpisu.")

    def _pokaz_stan(self, stan: StanPrzeksztalcenia) -> None:
        self._stan = stan
        self._banner_polaczenia.hide()
        if stan.data_wpisu is None:
            self._opis.setText(
                "Brak wpisu przekształcenia w bazie. Zapis daty wpisuje ją do dziennika zdarzeń; "
                "skutki zależą od rodzaju ksiąg bazy (JDG albo spółka)."
            )
        else:
            zdania = "<br>".join(stan.konsekwencje)
            self._opis.setText(f"Wpis do KRS: {stan.data_wpisu.isoformat()}. Z tej daty wynika:<br>{zdania}")
        self._ustaw_przyciski(zajety=False)

    # --- akcje ---

    def _zapisz_wpis(self) -> None:
        dialog = _DialogDaty(
            self,
            etykieta="Dzień wpisu spółki do KRS (włącznie):",
            tytul="Przekształcenie w spółkę",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dzien = dialog.data()
        odpowiedz = QMessageBox.question(
            self,
            "Zapisać wpis do KRS?",
            f"Zapisać {dzien.isoformat()} jako dzień wpisu spółki do KRS? Zapis idzie do dziennika "
            "zdarzeń i nie cofa się przyciskiem.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PRZ_ZAPISZ),
            polecenia.zapisz_przeksztalcenia,
            dzien,
            opis=f"Wpis przekształcenia {dzien.isoformat()}.",
        )

    def _korekta_wpisu(self) -> None:
        dialog = _DialogDaty(
            self,
            etykieta="Poprawna data wpisu spółki do KRS (włącznie):",
            tytul="Popraw datę wpisu przekształcenia",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dzien = dialog.data()
        odpowiedz = QMessageBox.question(
            self,
            "Poprawić datę wpisu?",
            f"Ustawić {dzien.isoformat()} jako dzień wpisu spółki do KRS? Poprzednia data zostaje w dzienniku "
            "zdarzeń razem z nową.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PRZ_KOREKTA),
            potwierdzone_w_dialogu(self._watek, polecenia.korekta_przeksztalcenia),
            dzien,
            opis=f"Korekta wpisu przekształcenia na {dzien.isoformat()}.",
        )

    def _zapisz_spis(self) -> None:
        dialog = _DialogSpisu(
            self,
            tytul="Spis z natury na dzień wpisu przekształcenia",
            poprzednie=self._spis_w_toku,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wiersze = dialog.wiersze()
        pusty = dialog.spis_pusty()
        self._spis_w_toku = (wiersze, pusty)
        try:
            sumy = _sumy_spisu_tekst(wiersze, pusty)
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zapisać spis na dzień wpisu?",
            f"Zapisać spis z natury ({len(wiersze)} pozycji"
            + (", spis bez towarów" if pusty else "")
            + f"), {sumy}? Remanent końcowy zapisuje się nieodwracalnie.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PRZ_SPIS),
            polecenia.zapisz_spis_przeksztalcenia,
            wiersze,
            spis_pusty=pusty,
            opis="Spis z natury na dzień wpisu przekształcenia.",
        )

    def _pokaz_wykaz(self) -> None:
        self._ustaw_przyciski(zajety=True)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PRZ_WYKAZ),
            polecenia.pobierz_wykaz_przeksztalcenia,
            opis="Wykaz składników majątku na dzień wpisu przekształcenia.",
        )

    # --- wyniki ---

    def obsluguje(self, id_polecenia: object) -> bool:
        return id_polecenia in self._idy

    def wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == self._id(_POL_PRZ_STAN):
            assert isinstance(wynik, StanPrzeksztalcenia)
            self._pokaz_stan(wynik)
            return
        if id_polecenia == self._id(_POL_PRZ_ZAPISZ):
            assert isinstance(wynik, WynikPrzeksztalcenia)
            QMessageBox.information(
                self,
                "Wpis zapisany",
                f"Wpis przekształcenia {wynik.data_wpisu.isoformat()} zapisany w dzienniku zdarzeń.\n\n"
                + "\n".join(wynik.konsekwencje),
            )
            self.zapisano.emit()
        elif id_polecenia == self._id(_POL_PRZ_KOREKTA):
            assert isinstance(wynik, WynikKorekty)
            QMessageBox.information(
                self,
                "Wpis poprawiony",
                f"Wpis przekształcenia poprawiony z {wynik.data_poprzednia.isoformat()} na "
                f"{wynik.data_wpisu.isoformat()}. Obie daty są w dzienniku zdarzeń.\n\n"
                + "\n".join(wynik.konsekwencje),
            )
            self.zapisano.emit()
        elif id_polecenia == self._id(_POL_PRZ_SPIS):
            assert isinstance(wynik, WynikSpisu)
            self._spis_w_toku = None
            QMessageBox.information(
                self,
                "Spis zapisany",
                f"Spis z natury na {wynik.dzien.isoformat()} zapisany.\n"
                f"Wartość: {formatuj_kwote(wynik.wartosc)} zł. "
                f"Podatek należny VAT: {formatuj_kwote(wynik.podatek_vat)} zł.",
            )
        elif id_polecenia == self._id(_POL_PRZ_WYKAZ):
            assert isinstance(wynik, tuple)
            # JDG nie ma wspólników, więc wykaz przekształcenia nie niesie kwoty wypłaconej wspólnikom.
            QMessageBox.information(self, "Wykaz składników", _tekst_wykazu(wynik, None))
        self._kontekst.wyslij(self._watek, self._id(_POL_PRZ_STAN), polecenia.pobierz_stan_przeksztalcenia, opis="Stan przekształcenia.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Odczyt stanu bez połączenia nie jest czynnością użytkownika: stan jest na serwerze, więc
        # sekcja mówi o tym sama, bez okna błędu przy każdym odświeżeniu ekranu.
        if id_polecenia == self._id(_POL_PRZ_STAN) and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            self._stan = None
            self._opis.setText("Stan przekształcenia jest na serwerze, a okno pracuje bez połączenia.")
            self._ustaw_przyciski(zajety=False)
            return
        self._ustaw_przyciski(zajety=False)
        pokaz_blad_domenowy(self, wyjatek)


def _sumy_spisu_tekst(wiersze: tuple[str, ...], spis_pusty: bool) -> str:
    """Wartość i VAT spisu z usługi, zanim pytanie je pokaże. Odmowa idzie wyjątkiem do wołającego."""
    wartosc, podatek_vat = polecenia.sumy_spisu_zakonczenia(wiersze, spis_pusty=spis_pusty)
    return f"wartość {formatuj_kwote(wartosc)} zł, podatek należny VAT {formatuj_kwote(podatek_vat)} zł"


def _tekst_wykazu(skladniki: tuple[WierszWykazu, ...], wyplacone_wspolnikom_zl: str | None) -> str:
    """Wykaz jako tekst: jeden składnik w wierszu. Brak składników to zdanie, nie pusta lista. Kwota wypłacona
    wspólnikom idzie osobno: tylko spółka cywilna ją ma (art. 24 ust. 3a ustawy o PIT), JDG przekazuje `None`."""
    linie = [
        f"{w.lp}. {w.nazwa}; nabycie {w.data_nabycia.isoformat()}; "
        f"wydatki na nabycie {formatuj_kwote(w.wydatki)} zł; wartość początkowa "
        f"{formatuj_kwote(w.wartosc_poczatkowa)} zł; metoda {w.metoda_amortyzacji}; "
        f"odpisy {formatuj_kwote(w.suma_odpisow)} zł; w kosztach {formatuj_kwote(w.zaliczone_do_kosztow)} zł"
        for w in skladniki
    ] or ["Na dzień zakończenia nie ma składników majątku w ewidencji."]
    if wyplacone_wspolnikom_zl is not None:
        linie.append(
            f"Wypłacone środki pieniężne należne wspólnikom na dzień zakończenia: {wyplacone_wspolnikom_zl}."
        )
    return "\n".join(linie)
