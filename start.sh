#!/bin/sh
# Starts the terminal. macOS: double-click start.command. Linux: sh start.sh
# Looks for Python 3.9 or newer. If there is none, it offers to download a portable Python into this folder only (runtime/); nothing is installed on the computer.
# Options are passed on: sh start.sh --offline    To pick a Python: BT_PYTHON=/path/python3 sh start.sh
# Eski adlar baslat.sh ve baslat.command bu dosyayı çağırır.
CDPATH='' cd -- "$(dirname -- "$0")" || exit 1

# İletiler İngilizce; bilgisayarın dili Türkçeyse Türkçe
dil=${BT_LANG:-${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}}
case "$dil" in ""|C|C.*|POSIX) [ "$(uname -s)" = Darwin ] && dil=$(defaults read -g AppleLocale 2>/dev/null);; esac
yaz() { case "$dil" in tr*) printf '%s\n' "$2";; *) printf '%s\n' "$1";; esac; }

if [ ! -f bt/__main__.py ]; then
  yaz "The program files are not in this folder: $(pwd)" "Program dosyaları bu klasörde yok: $(pwd)"
  yaz "Do not move the start file on its own. Extract the whole folder and run the start file inside it." "Başlatma dosyasını tek başına taşıma. Klasörün tamamını çıkar, içindeki başlatma dosyasını çalıştır."
  exit 1
fi

SURUM=3.13.18
TARIH=20261215
KAYNAK=https://github.com/astral-sh/python-build-standalone/releases/download
OZET=
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)               TUR=aarch64-apple-darwin;       OZET=d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8;;
  Darwin-x86_64)              TUR=x86_64-apple-darwin;        OZET=f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0;;
  Linux-x86_64)               TUR=x86_64-unknown-linux-gnu;   OZET=ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7;;
  Linux-aarch64|Linux-arm64)  TUR=aarch64-unknown-linux-gnu;  OZET=6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d;;
  *)                          TUR=;;
esac

uygun() { "$1" -c 'import sys, sqlite3, ssl; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; }

bul() {
  if [ -n "${BT_PYTHON:-}" ]; then
    if p=$(command -v "$BT_PYTHON" 2>/dev/null) && uygun "$p"; then PY=$p; return 0; fi
    yaz "BT_PYTHON cannot be used or is older than 3.9: $BT_PYTHON. Looking for another Python." "BT_PYTHON kullanılamıyor ya da 3.9'dan eski: $BT_PYTHON. Başka bir Python aranıyor."; BT_PYTHON=
  fi
  if [ -n "$TUR" ] && [ -x "runtime/$TUR/python/bin/python3" ] && uygun "runtime/$TUR/python/bin/python3"; then PY="runtime/$TUR/python/bin/python3"; return 0; fi
  for a in python3 python3.15 python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
    p=$(command -v "$a" 2>/dev/null) || continue
    # Geliştirici araçları kurulu değilken bu kısayol bir kurulum penceresi açar; denenmez.
    if [ "$p" = /usr/bin/python3 ] && [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
    if uygun "$p"; then PY=$p; return 0; fi
  done
  return 1
}

indir() {
  if [ -z "$OZET" ]; then yaz "There is no ready-made Python for this kind of computer. Install Python 3.9 or newer from python.org and try again." "Bu bilgisayar türü için hazır Python yok. python.org adresinden Python 3.9 ya da yenisini kurup yeniden dene."; return 1; fi
  echo
  yaz "No suitable Python was found on this computer (3.9 or newer is needed)." "Bu bilgisayarda uygun bir Python bulunamadı (3.9 ya da yenisi gerekiyor)."
  yaz "Download a portable Python $SURUM (about 25-30 MB) into this folder? [Y/n]" "Taşınabilir Python $SURUM (yaklaşık 25-30 MB) bu klasöre indirilsin mi? [E/h]"
  read -r y || y=n
  case "$y" in h|H|n|N) yaz "Not downloaded. You can install Python from python.org and try again." "İndirilmedi. python.org adresinden Python kurup yeniden deneyebilirsin."; return 1;; esac
  d="runtime/$TUR"; f="$d/python.tar.gz"
  mkdir -p "$d" 2>/dev/null && [ -w "$d" ] || { yaz "This folder cannot be written to: $(pwd). Copy it into one of your own folders, such as Documents, and run it from there." "Bu klasöre yazılamıyor: $(pwd). Klasörü Belgeler gibi kendi klasörlerinden birine kopyalayıp oradan çalıştır."; return 1; }
  u="$KAYNAK/$TARIH/cpython-$SURUM%2B$TARIH-$TUR-install_only_stripped.tar.gz"
  if command -v curl >/dev/null 2>&1; then curl -fL --retry 3 --progress-bar -o "$f" "$u"; else wget -O "$f" "$u"; fi || { rm -f "$f"; yaz "The download failed. Check your internet connection and try again." "İndirilemedi. İnternet bağlantını denetleyip yeniden dene."; return 1; }
  if command -v shasum >/dev/null 2>&1; then o=$(shasum -a 256 "$f"); else o=$(sha256sum "$f"); fi
  if [ "${o%% *}" != "$OZET" ]; then rm -f "$f"; yaz "The checksum of the downloaded file did not match, so it was deleted. Try again." "İnen dosyanın özeti beklenenle uyuşmadı; dosya silindi. Yeniden dene."; return 1; fi
  tar -xzf "$f" -C "$d" && rm -f "$f" || { yaz "The file could not be extracted." "Dosya açılamadı."; return 1; }
}

bul || { indir && bul; } || { echo; yaz "The terminal could not be started." "Terminal başlatılamadı."; exit 1; }
[ "${BT_DENEME:-}" ] && { echo "$PY"; exit 0; }
exec "$PY" -m bt "$@"
