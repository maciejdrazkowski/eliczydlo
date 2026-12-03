"use strict";

// Powiększenie zrzutu w oknie dialogowym. Bez skryptu odnośnik otwiera sam plik zrzutu; na wąskim
// ekranie też, bo tam okno dialogowe nie dałoby większego obrazu niż miniatura, a plik da się przybliżyć.
(() => {
  const okno = document.getElementById("podglad");
  if (!okno || typeof okno.showModal !== "function") {
    return;
  }
  const miejsce = okno.querySelector(".podglad-obraz");
  const podpis = okno.querySelector("figcaption");
  const linki = Array.from(document.querySelectorAll("a.zrzut"));
  const waski = window.matchMedia("(max-width: 760px)");
  let biezacy = -1;

  function pokaz(indeks) {
    biezacy = (indeks + linki.length) % linki.length;
    const link = linki[biezacy];
    const miniatura = link.querySelector("img");
    const obraz = document.createElement("img");
    obraz.src = link.getAttribute("href");
    obraz.alt = miniatura ? miniatura.alt : "";
    if (miniatura) {
      obraz.width = miniatura.width;
      obraz.height = miniatura.height;
    }
    miejsce.replaceChildren(obraz);
    const opis = link.closest("figure").querySelector("figcaption");
    podpis.textContent = opis ? opis.textContent : "";
  }

  linki.forEach((link, indeks) => {
    link.addEventListener("click", (zdarzenie) => {
      if (waski.matches || zdarzenie.ctrlKey || zdarzenie.metaKey || zdarzenie.shiftKey || zdarzenie.button !== 0) {
        return;
      }
      zdarzenie.preventDefault();
      pokaz(indeks);
      okno.showModal();
    });
  });

  okno.querySelector(".podglad-zamknij").addEventListener("click", () => okno.close());
  okno.querySelector(".podglad-poprzedni").addEventListener("click", () => pokaz(biezacy - 1));
  okno.querySelector(".podglad-nastepny").addEventListener("click", () => pokaz(biezacy + 1));

  // Kliknięcie w przyciemnione tło poza oknem zamyka podgląd.
  okno.addEventListener("click", (zdarzenie) => {
    if (zdarzenie.target !== okno) {
      return;
    }
    const r = okno.getBoundingClientRect();
    const poza = zdarzenie.clientX < r.left || zdarzenie.clientX > r.right
      || zdarzenie.clientY < r.top || zdarzenie.clientY > r.bottom;
    if (poza) {
      okno.close();
    }
  });

  okno.addEventListener("keydown", (zdarzenie) => {
    if (zdarzenie.key === "ArrowLeft") {
      pokaz(biezacy - 1);
    } else if (zdarzenie.key === "ArrowRight") {
      pokaz(biezacy + 1);
    }
  });

  okno.addEventListener("close", () => {
    if (biezacy >= 0) {
      linki[biezacy].focus();
    }
  });
})();
