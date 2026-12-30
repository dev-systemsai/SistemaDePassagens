"use strict";

const confirmDialog = document.querySelector("#confirm-dialog");
let pendingForm = null;

document.addEventListener("submit", (event) => {
  const form = event.target;
  const message = form.dataset.confirm;
  if (!message || form.dataset.confirmed === "true") return;
  event.preventDefault();
  if (!confirmDialog?.showModal) {
    if (window.confirm(message)) {
      if (form.hasAttribute("data-delete")) form.elements._confirmado.value = "sim";
      HTMLFormElement.prototype.submit.call(form);
    }
    return;
  }
  pendingForm = form;
  confirmDialog.querySelector("h2").textContent = message;
  confirmDialog.showModal();
  confirmDialog.querySelector("[data-decline]").focus();
});

confirmDialog?.querySelector("[data-decline]").addEventListener("click", () => confirmDialog.close());
confirmDialog?.querySelector("[data-accept]").addEventListener("click", () => {
  const form = pendingForm;
  if (!form) return;
  form.dataset.confirmed = "true";
  if (form.hasAttribute("data-delete")) form.elements._confirmado.value = "sim";
  confirmDialog.close();
  form.requestSubmit();
  delete form.dataset.confirmed;
});
confirmDialog?.addEventListener("close", () => { pendingForm = null; });

document.querySelector("[data-switch-company]")?.addEventListener("change", (event) => {
  event.target.form.requestSubmit();
});
const toggle = document.querySelector("[data-menu-toggle]");
function setMenu(open) {
  document.body.classList.toggle("menu-open", open);
  toggle?.setAttribute("aria-expanded", String(open));
  const overlay = document.querySelector("[data-menu-close]");
  if (overlay) overlay.hidden = !open;
  if (open) document.querySelector(".sidebar nav a")?.focus();
  else toggle?.focus();
}
toggle?.addEventListener("click", () => setMenu(!document.body.classList.contains("menu-open")));
document.querySelector("[data-menu-close]")?.addEventListener("click", () => setMenu(false));

const passwordButton = document.querySelector("[data-password]");
passwordButton?.addEventListener("click", () => {
  const input = passwordButton.previousElementSibling;
  const visible = input.type === "password";
  input.type = visible ? "text" : "password";
  passwordButton.setAttribute("aria-label", visible ? "Ocultar senha" : "Mostrar senha");
});

const purpose = document.querySelector('select[name="finalidade"]');
purpose?.addEventListener("change", () => {
  const category = purpose.value === "P006_CAT_PADRAO";
  purpose.form.querySelector("[data-category]").hidden = !category;
  purpose.form.querySelector("[data-content]").hidden = category;
  const description = purpose.form.elements.A01_Descricao;
  if (!description.value || description.value === description.dataset.suggestion) {
    description.value = purpose.value ? purpose.selectedOptions[0].textContent : "";
    description.dataset.suggestion = description.value;
  }
});

const movementForm = document.querySelector("[data-movement-form]");
if (movementForm) {
  const authorization = movementForm.elements.HPA_CodgAutorizacao;
  const reservations = movementForm.elements.HPA_QtdeVagasReser;
  const updateCapacity = () => {
    const option = authorization.selectedOptions[0];
    const seats = option?.dataset.seats;
    movementForm.querySelector("[data-capacity]").textContent = seats ?? "—";
    movementForm.querySelector("[data-available]").textContent =
      seats ? Math.max(0, Number(seats) - Number(reservations.value || 0)) : "—";
  };
  authorization.addEventListener("change", () => {
    const option = authorization.selectedOptions[0];
    movementForm.elements.HPA_CodgMotorista.value = option?.dataset.driver || "";
    movementForm.elements.HPA_CodgCobrador.value = option?.dataset.collector || "";
    updateCapacity();
  });
  reservations.addEventListener("input", updateCapacity);
  updateCapacity();
}

const saleForm = document.querySelector("#quick-sale");
saleForm?.addEventListener("submit", (event) => {
  if (saleForm.dataset.pending || event.submitter?.name !== "DPA_FormaPagto") {
    event.preventDefault();
    return;
  }
  saleForm.dataset.pending = "true";
});
window.addEventListener("pageshow", () => {
  if (saleForm) delete saleForm.dataset.pending;
});
const receiptLink = document.querySelector("[data-receipt-download]");
if (receiptLink) {
  receiptLink.click();
  const url = new URL(location.href);
  url.searchParams.delete("comprovante");
  history.replaceState(null, "", url);
}
document.querySelectorAll(".reserve-actions form").forEach((form) => {
  form.addEventListener("formdata", (event) => {
    const route = saleForm.querySelector('input[name="DPA_CodgRota"]:checked');
    if (route) event.formData.set("rota", route.value);
  });
});

document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || confirmDialog?.open) return;
  if (document.body.classList.contains("menu-open")) {
    if (event.key === "Escape") {
      event.preventDefault();
      setMenu(false);
    }
    return;
  }
  if (event.target.closest('input:not([type="radio"]):not([type="checkbox"]), textarea, select, [contenteditable]')) return;
  const ticketActions = document.querySelector("[data-ticket-worklist]");
  const scope = event.key === "F11" && ticketActions && !event.target.closest(".sales-grid")
    ? ticketActions : document;
  const target = [...scope.querySelectorAll("[data-shortcut]")].find(
    (element) => element.dataset.shortcut === event.key
  );
  if (target) {
    event.preventDefault();
    if (!target.disabled && !event.repeat) target.click();
  }
});

document.querySelector("[data-print]")?.addEventListener("click", () => window.print());
if (document.querySelector("[data-auto-print]")) window.addEventListener("load", () => window.print());

const movementBars = document.querySelectorAll(".movement-actions:not([data-cash-actions])");
if (movementBars.length) {
  const refreshActions = () => {
    const selected = document.querySelector("[data-movement-row] input:checked");
    const template = document.getElementById("actions-" + (selected?.value ?? "0"));
    document.querySelectorAll("[data-journey]").forEach(panel => {
      panel.hidden = panel.dataset.journey !== selected?.value;
    });
    movementBars.forEach(bar => bar.replaceChildren(template.content.cloneNode(true)));
  };
  document.querySelectorAll("[data-movement-row]").forEach(row => {
    const radio = row.querySelector("input");
    radio.addEventListener("change", refreshActions);
    row.addEventListener("click", event => {
      if (!event.target.closest("a,input")) radio.click();
    });
  });
  refreshActions();
}
document.querySelector("[data-release-alert]")?.showModal();

const sidebar = document.querySelector("#sidebar");
if (sidebar) {
  const shell = sidebar.closest(".shell");
  const toggle = sidebar.querySelector("[data-sidebar-toggle]");
  const desktop = matchMedia("(min-width:841px)");
  let pinned = localStorage.getItem("menu-lateral") === "aberto";
  let hovering = false;
  function renderSidebar() {
    const compact = desktop.matches && !pinned && !hovering;
    shell.classList.toggle("sidebar-compact", compact);
    toggle.title = pinned ? "Recolher menu" : "Fixar menu expandido";
    toggle.setAttribute("aria-label", toggle.title);
    toggle.setAttribute("aria-expanded", String(!compact));
    toggle.setAttribute("aria-pressed", String(pinned));
  }
  toggle.addEventListener("click", () => {
    pinned = !pinned;
    hovering = false;
    localStorage.setItem("menu-lateral", pinned ? "aberto" : "auto");
    renderSidebar();
  });
  sidebar.addEventListener("pointerenter", event => {
    hovering = event.pointerType !== "touch";
    renderSidebar();
  });
  sidebar.addEventListener("pointerleave", () => {
    hovering = false;
    renderSidebar();
  });
  sidebar.querySelectorAll(".nav-link").forEach(link => link.title = link.textContent.trim());
  sidebar.querySelector(".brand").setAttribute("aria-label", "Sistema de Passagens");
  desktop.addEventListener("change", renderSidebar);
  renderSidebar();
}

const cepInput = document.querySelector('input[name="MOT_Cep"], input[name="COB_Cep"], input[name="PRO_Cep"]');
if (cepInput) {
  const prefix = cepInput.name.split("_")[0];
  const status = document.createElement("small");
  status.setAttribute("role", "status");
  cepInput.after(status);
  let revision = 0;
  cepInput.addEventListener("input", () => {
    revision++;
    status.textContent = "";
  });
  cepInput.addEventListener("change", async () => {
    const cep = cepInput.value.trim().replace("-", "");
    const current = ++revision;
    if (!cep) return;
    if (!/^\d{8}$/.test(cep)) {
      status.textContent = "Informe um CEP com oito dígitos.";
      return;
    }
    const fields = Object.entries({Endereco:"logradouro", Bairro:"bairro", Cidade:"localidade", UF:"uf"})
      .map(([name,key]) => {
        const input = cepInput.form.elements[prefix + "_" + name];
        return {input, key, previous:input.value};
      });
    status.textContent = "Consultando CEP…";
    try {
      const response = await fetch("https://viacep.com.br/ws/" + cep + "/json/", {signal:AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error();
      const address = await response.json();
      if (current !== revision) return;
      if (address.erro) {
        status.textContent = "CEP não encontrado. Preencha o endereço manualmente.";
        return;
      }
      for (const {input, key, previous} of fields) {
        if (input.value === previous) input.value = address[key] || "";
      }
      status.textContent = "CEP consultado. Confira os dados do endereço.";
    } catch {
      if (current === revision) status.textContent = "Consulta indisponível. Preencha o endereço manualmente.";
    }
  });
}

document.querySelectorAll("[data-driver-tip]").forEach(link => {
  const tip = document.getElementById(link.dataset.driverTip);
  document.body.append(tip);
  function hide() { tip.hidden = true; }
  function show() {
    document.querySelectorAll(".driver-tip:not([hidden])").forEach(other => other.hidden = true);
    tip.hidden = false;
    const anchor = link.getBoundingClientRect();
    const below = anchor.bottom + 6;
    tip.style.left = Math.max(8, Math.min(anchor.left, innerWidth - tip.offsetWidth - 8)) + "px";
    tip.style.top = Math.max(8, below + tip.offsetHeight <= innerHeight ? below : anchor.top - tip.offsetHeight - 6) + "px";
  }
  link.addEventListener("mouseenter", show);
  link.addEventListener("mouseleave", hide);
  link.addEventListener("focus", show);
  link.addEventListener("blur", hide);
  link.addEventListener("keydown", event => { if (event.key === "Escape") hide(); });
  window.addEventListener("scroll", hide, true);
  window.addEventListener("resize", hide);
});

const suspensionType = document.querySelector('select[name="SUS_TipoPessoa"]');
if (suspensionType) {
  const targets = ["Motorista", "Cobrador", "Proprietario", "Autorizacao"];
  const updateSuspensionFields = () => {
    targets.forEach((target, index) => {
      const field = suspensionType.form.elements["SUS_Codg" + target];
      const active = Number(suspensionType.value) === index + 1;
      field.disabled = !active;
      field.required = active;
    });
  };
  suspensionType.addEventListener("change", updateSuspensionFields);
  updateSuspensionFields();
}

const cashForm = document.querySelector("[data-account-totals]");
if (cashForm) {
  const movementType = cashForm.elements.MCA_TIPO_MOVTO;
  const destination = cashForm.elements.MCA_CODG_CONTA_DEST;
  function updateDestination() {
    const transfer = movementType.value === "T";
    destination.disabled = !transfer;
    destination.required = transfer;
    if (!transfer) {
      destination.value = "";
      destination.dispatchEvent(new Event("change"));
    }
  }
  movementType.addEventListener("change", updateDestination);
  updateDestination();
  const totals = JSON.parse(cashForm.dataset.accountTotals);
  cashForm.querySelectorAll("[data-account-field]").forEach(field => {
    const account = field.querySelector("select");
    const balance = field.querySelector("small span");
    const showBalance = () => { balance.textContent = totals[account.value] ?? "—"; };
    account.addEventListener("change", showBalance);
    showBalance();
  });
}

const cashActions = document.querySelector("[data-cash-actions]");
if (cashActions) {
  const controls = document.querySelectorAll('[name="cash-row"]');
  function selectCash(control) {
    const form = cashActions.querySelector("form");
    form.action = control.dataset.reverse;
    form.querySelector("button").disabled = control.dataset.eligible !== "1";
    cashActions.querySelectorAll("[data-cash-view]").forEach(button => {
      button.disabled = false;
      button.onclick = () => location.assign(control.dataset[button.dataset.cashView]);
    });
  }
  controls.forEach(control => {
    control.addEventListener("change", () => selectCash(control));
    control.closest("tr").addEventListener("click", event => {
      if (!event.target.closest("a,button,input")) control.click();
    });
    if (control.checked) selectCash(control);
  });
}

const ticketList = document.querySelector("[data-ticket-worklist]");
if (ticketList) {
  const cancel = ticketList.querySelector('[data-ticket-action="cancel"]');
  const print = ticketList.querySelector('[data-ticket-action="print"]');
  function selectTicket(radio) {
    cancel.form.action = radio.dataset.cancel;
    cancel.disabled = !radio.dataset.cancel;
    print.form.action = radio.dataset.printUrl;
    print.disabled = !radio.dataset.printUrl;
  }
  ticketList.querySelectorAll('[name="selected-ticket"]').forEach(radio => {
    radio.addEventListener("change", () => selectTicket(radio));
    radio.closest("tr").addEventListener("click", event => {
      if (event.target !== radio) { radio.focus(); radio.click(); }
    });
    if (radio.checked) selectTicket(radio);
  });
}
