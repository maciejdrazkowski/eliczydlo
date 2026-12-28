"""`ui.js` pokazuje pole zależne od rodzaju tylko przy tym rodzaju.

Pole z `data-przy-rodzaju` jest ukryte i wyłączone przy innym rodzaju, więc nie idzie w żądaniu. Przy starcie
strony skrypt też to ustawia, bo formularz może być otwarty już z innym rodzajem.
Prawdziwy plik biegnie w Node z atrapą dokumentu, tak jak w `test_ui_js_odmowy.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import eliczydlo.web

_UI_JS = Path(eliczydlo.web.__file__).parent / "static" / "ui.js"
_SKRYPT = r"""
const fs=require("fs"),vm=require("vm");const zd={};
function el(){return{attrs:{},classList:{contains(){return false},add(){},remove(){},toggle(){}},setAttribute(k,v){this.attrs[k]=v},getAttribute(k){return k in this.attrs?this.attrs[k]:null},hasAttribute(k){return k in this.attrs},querySelector(){return null},querySelectorAll(){return []},matches(){return false},parentNode:{},nextElementSibling:null}}
const formularz=el();const rodzaj=el();rodzaj.name="rodzaj";rodzaj.value="koszt";rodzaj.form=formularz;
const pole=el();pole.attrs["data-przy-rodzaju"]="nkup";
const kontrolka=el();kontrolka.disabled=false;
pole.querySelector=(s)=>s==="input, select"?kontrolka:null;
formularz.querySelector=(s)=>s==='select[name="rodzaj"]'?rodzaj:(s==="[data-przy-rodzaju]"?pole:null);
formularz.querySelectorAll=(s)=>s==="[data-przy-rodzaju]"?[pole]:[];
formularz.hasAttribute=()=>false;
const doc={addEventListener(n,f){(zd[n]=zd[n]||[]).push(f)},createElement:el,querySelectorAll:(s)=>s==="form"?[formularz]:[],querySelector:()=>null,getElementById:()=>null,documentElement:el(),body:el()};
const w={matchMedia:()=>({matches:true,addEventListener(){}}),addEventListener(){}};
vm.runInNewContext(fs.readFileSync(process.argv[2],"utf8"),{document:doc,window:w,location:{hash:""},history:{},setTimeout,crypto:{},navigator:{},localStorage:{getItem(){return null}},console});
// [ukryte, wyłączone] pola i kontrolki w środku.
const stan=()=>[pole.hidden,kontrolka.disabled];
const przyStarcie=stan();
function zmienRodzaj(wartosc){rodzaj.value=wartosc;zd["change"].forEach(f=>f({target:rodzaj}));return stan();}
console.log(JSON.stringify([przyStarcie,zmienRodzaj("nkup"),zmienRodzaj("koszt")]));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="test wymaga Node.js")
def test_pole_przy_rodzaju_zyje_tylko_przy_tym_rodzaju(tmp_path: Path):
    skrypt = tmp_path / "ui_przy_rodzaju.js"
    skrypt.write_text(_SKRYPT, encoding="utf-8")
    bieg = subprocess.run(
        ["node", str(skrypt), str(_UI_JS)],
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=60,
    )
    przy_starcie, po_nkup, po_innym = json.loads(bieg.stdout)
    # Przy starcie rodzaj to „koszt”: pole ukryte i wyłączone, więc nie idzie w żądaniu.
    assert przy_starcie == [True, True]
    # Wybór nkup pokazuje pole i je włącza.
    assert po_nkup == [False, False]
    # Powrót do innego rodzaju chowa je znowu, zanim formularz zostanie wysłany.
    assert po_innym == [True, True]


_SKRYPT_STATUS = r"""
const fs=require("fs"),vm=require("vm");const zd={};
function el(){return{attrs:{},classList:{contains(){return false},add(){},remove(){},toggle(){}},setAttribute(k,v){this.attrs[k]=v},getAttribute(k){return k in this.attrs?this.attrs[k]:null},hasAttribute(k){return k in this.attrs},querySelector(){return null},querySelectorAll(){return []},matches(){return false},parentNode:{},nextElementSibling:null}}
const formularz=el();const lista=el();lista.name="status_vat";lista.value="zwolniony";lista.form=formularz;
const pole=el();pole.attrs["data-przy-statusie"]="zwolniony";
formularz.querySelector=(s)=>s==="select[name=\"status_vat\"]"?lista:null;
formularz.querySelectorAll=(s)=>s==="[data-przy-statusie]"?[pole]:[];
formularz.hasAttribute=()=>false;
const doc={addEventListener(n,f){(zd[n]=zd[n]||[]).push(f)},createElement:el,querySelectorAll:(s)=>s==="form"?[formularz]:[],querySelector:()=>null,getElementById:()=>null,documentElement:el(),body:el()};
const w={matchMedia:()=>({matches:true,addEventListener(){}}),addEventListener(){}};
vm.runInNewContext(fs.readFileSync(process.argv[2],"utf8"),{document:doc,window:w,location:{hash:""},history:{},setTimeout,crypto:{},navigator:{},localStorage:{getItem(){return null}},console});
// Stan pola z data-przy-statusie: true = wyłączone (nie idzie w żądaniu).
function zmienStatus(wartosc){lista.value=wartosc;zd["change"].forEach(f=>f({target:lista}));return pole.disabled;}
console.log(JSON.stringify([zmienStatus("zwolniony"),zmienStatus("czynny"),zmienStatus("")]));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="test wymaga Node.js")
def test_pole_przy_statusie_z_lista_zyje_przy_wybranym_statusie(tmp_path: Path):
    """Na stronie „zaplanuj” i „popraw” status VAT to lista select, nie radio. Pole zwolnienia z art. 113 ma być
    aktywne przy „zwolniony”, zablokowane przy „czynny”, a przy „bez zmian” (pusta wartość) wszystkie aktywne.
    Ręcznie: false, true, false."""
    skrypt = tmp_path / "ui_przy_statusie.js"
    skrypt.write_text(_SKRYPT_STATUS, encoding="utf-8")
    bieg = subprocess.run(
        ["node", str(skrypt), str(_UI_JS)],
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=60,
    )
    assert json.loads(bieg.stdout) == [False, True, False]
