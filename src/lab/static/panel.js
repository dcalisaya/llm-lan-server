const refresh = document.querySelector("#refresh");
const status = document.querySelector("#status");
const hardwareList = document.querySelector("#hardware");
const engineList = document.querySelector("#engine");
const runtimeList = document.querySelector("#runtimes");
const recommendationBox = document.querySelector("#recommendation");
const assumptionsBox = document.querySelector("#assumptions");
const profilesBox = document.querySelector("#profiles");
const format = new Intl.NumberFormat("es", { maximumFractionDigits: 1 });

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function memory(value, divisor = 1024 ** 3) {
  return value == null ? "Sin datos" : `${format.format(value / divisor)} GiB`;
}

function renderHardware(hardware) {
  const gpus = hardware.gpus.map(gpu => {
    if (gpu.memory_total_mib == null) return gpu.name;
    const free = gpu.memory_free_mib == null ? "" : ` · ${memory(gpu.memory_free_mib, 1024)} libres`;
    return `${gpu.name} · ${memory(gpu.memory_total_mib, 1024)} de VRAM${free}`;
  });
  const values = [
    ["Sistema", `${hardware.system} · ${hardware.architecture}`],
    ["Procesador", hardware.cpu || "Sin datos"],
    [hardware.memory_shared_with_gpu ? "Memoria unificada" : "Memoria RAM", memory(hardware.memory_bytes)],
    ["Espacio libre en el volumen", memory(hardware.disk_free_bytes)],
    ["GPU", gpus.join(" / ") || "Sin datos"],
  ];
  hardwareList.replaceChildren(...values.map(([label, value]) => {
    const group = document.createElement("div");
    group.append(element("dt", label), element("dd", value));
    return group;
  }));
}

const ENGINE_SOURCE_LABELS = {
  env: "variable LLAMA_CPP_PATH",
  registry: "registro de modelos",
  path: "PATH del sistema",
  "local-build": "compilación local",
};

function renderEngine(engine) {
  if (!engine) {
    engineList.replaceChildren();
    return;
  }
  const found = Boolean(engine.path);
  const values = [
    ["Estado", found ? "Disponible" : "No encontrado"],
    ["Fuente", found ? (ENGINE_SOURCE_LABELS[engine.source] || engine.source) : "—"],
    ["Ruta", engine.path || "Sin binario utilizable"],
    ["Motivo", engine.reason || ""],
  ];
  engineList.replaceChildren(...values
    .filter(([, value]) => value)
    .map(([label, value]) => {
      const group = document.createElement("div");
      group.append(element("dt", label), element("dd", value));
      return group;
    }));
}

function renderRuntimes(runtimes) {
  if (!runtimes.length) {
    runtimeList.replaceChildren(element("p", "Esta plataforma todavía está pendiente de validación."));
    return;
  }
  runtimeList.replaceChildren(...runtimes.map(runtime => {
    const card = document.createElement("article");
    card.append(
      element("h3", runtime.name),
      element("p", runtime.available ? "Comando detectado" : "Pendiente de instalación"),
      element("p", runtime.profile),
      element("p", runtime.note),
    );
    if (!runtime.available) {
      const code = element("code", runtime.install);
      const terminal = document.createElement("pre");
      terminal.append(code);
      card.append(terminal);
    }
    return card;
  }));
}

function renderRecommendation(recommendation) {
  if (!recommendation) {
    recommendationBox.replaceChildren(element("p", "Instala Rust y ejecuta make lab para construir el recomendador."));
    return;
  }
  if (recommendation.error) {
    recommendationBox.replaceChildren(element("p", recommendation.error));
    return;
  }
  const profile = recommendation.profile;
  const cards = (recommendation.recommendations || []).map(item => {
    const card = document.createElement("article");
    card.append(element("h3", `${item.label} · ${item.runtime}`));
    card.append(element("p", `${item.context_tokens / 1024}K de contexto · estimación ${format.format(item.estimated_total_gib)} GiB`));
    const command = document.createElement("pre");
    command.append(element("code", item.command));
    card.append(command);
    return card;
  });
  const summary = element("p", `Perfil ${profile.label}. Reserva ${format.format(profile.system_reserve_gib)} GiB al sistema.`);
  if (!cards.length) cards.push(element("p", "No hay candidatos que quepan en el presupuesto estimado."));
  recommendationBox.replaceChildren(summary, ...cards, element("p", "Estimaciones iniciales; verifica el consumo real antes de subir el contexto."));
}

function renderAssumptions(recommendation) {
  const provenance = recommendation && recommendation.provenance;
  const assumed = provenance && provenance.assumed;
  if (!Array.isArray(assumed) || !assumed.length) {
    assumptionsBox.replaceChildren();
    return;
  }
  const list = document.createElement("ul");
  list.className = "assumptions";
  for (const item of assumed) list.append(element("li", item));
  assumptionsBox.replaceChildren(
    element("p", "Supuestos y estimaciones (valores del esquema o deducidos, no medidos):"),
    list,
  );
}

function renderProfiles(recommendation) {
  const profiles = recommendation && recommendation.profiles;
  if (!Array.isArray(profiles) || !profiles.length) {
    profilesBox.replaceChildren(element("p", "Ejecuta make lab con Rust instalado para ver los perfiles de memoria."));
    return;
  }
  const cards = profiles.map(profile => {
    const card = document.createElement("article");
    const title = profile.matched ? `${profile.label} · perfil de este equipo` : profile.label;
    card.append(element("h3", title));
    card.append(element("p", `Memoria ${profile.min_memory_gib}–${profile.max_memory_gib} GiB · reserva del sistema ${profile.system_reserve_gib} GiB`));
    const list = document.createElement("ul");
    list.className = "candidates";
    for (const candidate of profile.candidates || []) {
      const item = document.createElement("li");
      item.append(element("span", `${candidate.label} · ${candidate.runtime} · ${candidate.context_tokens / 1024}K de contexto · estimación ${format.format(candidate.estimated_total_gib)} GiB`));
      const pre = document.createElement("pre");
      pre.append(element("code", candidate.command));
      item.append(pre);
      list.append(item);
    }
    card.append(list);
    return card;
  });
  profilesBox.replaceChildren(...cards);
}

async function detect() {
  refresh.disabled = true;
  status.textContent = "Detectando el equipo…";
  try {
    const response = await fetch("/api/diagnostics");
    if (!response.ok) throw new Error("Diagnostics unavailable");
    const data = await response.json();
    renderHardware(data.hardware);
    renderEngine(data.engine);
    renderRuntimes(data.runtimes);
    renderRecommendation(data.recommendation);
    renderAssumptions(data.recommendation);
    renderProfiles(data.recommendation);
    status.textContent = "Diagnóstico actualizado.";
  } catch {
    status.textContent = "El diagnóstico no respondió. Verifica el panel en la terminal y vuelve a intentarlo.";
  } finally {
    refresh.disabled = false;
  }
}

refresh.addEventListener("click", detect);
detect();
