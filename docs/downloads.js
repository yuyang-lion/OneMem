// Expose a download only when the exact asset and checksum list exist on the latest stable release.
function desktopDownloads() {
  const labels = {
    zh: ["桌面安装包", "操作系统", "处理器", "下载", "查看全部版本", "正在检查发行版本…", "暂时无法提供直链，请查看发行页。", "请确认系统和处理器。Mac 的 Apple 芯片选 ARM64，Intel 选 x64。"],
    en: ["Desktop installers", "System", "Processor", "Download", "All releases", "Checking releases…", "No direct download available. Check the release page.", "Confirm your system and processor. On Mac, choose ARM64 for Apple silicon or x64 for Intel."],
    ja: ["デスクトップ版", "OS", "プロセッサ", "ダウンロード", "全リリース", "リリースを確認中…", "直接ダウンロードできません。リリースをご確認ください。", "OS と CPU を確認してください。Apple シリコンなら ARM64、Intel なら x64 です。"],
    ko: ["데스크톱 설치", "운영 체제", "프로세서", "다운로드", "모든 릴리스", "릴리스 확인 중…", "직접 다운로드할 수 없습니다. 릴리스를 확인하세요.", "시스템과 프로세서를 확인하세요. Mac은 Apple 칩의 경우 ARM64, Intel의 경우 x64를 선택하세요."],
    ru: ["Установка на компьютер", "Система", "Процессор", "Скачать", "Все выпуски", "Проверяем выпуски…", "Прямая ссылка недоступна. Проверьте страницу выпусков.", "Проверьте систему и процессор. Для Mac с чипом Apple выберите ARM64, с Intel — x64."]
  };
  const sourceOnly = {
    zh: "当前正式版尚未提供桌面安装包。", en: "The latest stable release has no desktop packages.",
    ja: "最新の正式版にはデスクトップ用パッケージがありません。",
    ko: "최신 정식 버전에는 데스크톱 설치 패키지가 없습니다.",
    ru: "В последнем стабильном выпуске нет установщиков."
  };
  const el = id => document.getElementById("dl-" + id);
  const system = el("system"), cpu = el("cpu"), link = el("asset"), sums = el("sums");
  const releases = "https://github.com/yuyang-lion/OneMem/releases";
  const ua = navigator.userAgent;
  const mobile = /Android|iPhone|iPad|iPod|CrOS/i.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const os = mobile ? "" : /Windows NT/i.test(ua) ? "windows" : /Macintosh/i.test(ua) ? "macos" :
    /Linux/i.test(ua) ? "linux" : "";
  const suffix = {windows: "-Setup.exe", macos: ".pkg", linux: ".tar.gz", deb: ".deb"};
  let locale = "zh", stableTag = "", pending = true, version = "", assets = new Set(), edited = false;
  system.value = os;
  if (os && /arm64|aarch64/i.test(ua)) cpu.value = "arm64";
  else if (os === "linux" && /x86_64|amd64/i.test(ua)) cpu.value = "x64";

  function render(lang) {
    if (lang) locale = lang;
    const text = labels[locale];
    el("title").textContent = text[0];
    el("preview").hidden = !!version;
    system.options[0].text = text[1];
    cpu.options[0].text = text[2];
    system.setAttribute("aria-label", text[1]);
    cpu.setAttribute("aria-label", text[2]);
    el("releases").textContent = text[4];
    const target = system.value === "deb" ? "linux" : system.value;
    const filename = 'OneMem-' + version + '-' + target + '-' + cpu.value + suffix[system.value];
    const available = !!(target && cpu.value && assets.has(filename) && assets.has("SHA256SUMS"));
    link.hidden = sums.hidden = !available;
    link.removeAttribute("href");
    sums.removeAttribute("href");
    if (available) {
      const base = releases + "/download/v" + version + "/";
      link.href = base + filename;
      sums.href = base + "SHA256SUMS";
      link.textContent = text[3] + " " + version + " · " + suffix[system.value].split(".").slice(1).join(".");
    }
    const status = el("status");
    if (pending) status.textContent = text[5];
    else if (stableTag && !assets.size) status.textContent = stableTag + " · " + sourceOnly[locale];
    else if (!version || (target && cpu.value && !available)) status.textContent = text[6];
    else status.textContent = available ? filename : text[7];
  }
  system.onchange = cpu.onchange = () => { edited = true; render(); };
  if (os && navigator.userAgentData?.getHighEntropyValues) {
    navigator.userAgentData.getHighEntropyValues(["architecture", "bitness", "wow64"]).then(info => {
      if (edited || !(info.bitness === "64" || info.wow64)) return;
      if (info.architecture === "arm") cpu.value = "arm64";
      if (info.architecture === "x86") cpu.value = "x64";
      render();
    }).catch(() => {});
  }
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 6000);
  fetch("https://api.github.com/repos/yuyang-lion/OneMem/releases/latest",
        {signal: abort.signal, credentials: "omit", referrerPolicy: "no-referrer"})
    .then(response => response.ok ? response.json() : null)
    .then(info => {
      if (!info || info.draft || info.prerelease || !/^v\d+\.\d+\.\d+$/.test(info.tag_name) || !Array.isArray(info.assets)) return;
      stableTag = info.tag_name;
      assets = new Set(info.assets.filter(a => a.state === "uploaded" && a.size > 0).map(a => a.name));
      if (assets.has("SHA256SUMS")) version = info.tag_name.slice(1);
    })
    .catch(() => {})
    .finally(() => { clearTimeout(timer); pending = false; render(); });
  return render;
}
