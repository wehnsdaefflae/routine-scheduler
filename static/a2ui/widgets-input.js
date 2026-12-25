// The Basic Catalog's six interactive components: Button · TextField · CheckBox · ChoicePicker · Slider ·
// DateTimeInput. A user's input is written back into the data model, and only there; a Button's gesture is
// what sends. An input over a literal has no path to write to, so it shows the value and refuses edits.

import { registerCatalog, BASIC_CATALOG_ID } from "./render.js";
import { callBasicFunction } from "./functions.js";
import { asText } from "./surface.js";

//: A label, its control and the validation message as one node, in the order a screen reader reads them.
function field(api, control, { label = "" } = {}) {
  const node = api.el("label", "a2-field");
  if (label) {
    const caption = api.el("span", "a2-label");
    caption.textContent = label;
    node.append(caption);
  }
  node.append(control);
  const invalid = api.checkMessage();
  if (invalid) {
    node.append(invalid);
    control.setAttribute("aria-invalid", "true");
  }
  return node;
}

//: One option of a ChoicePicker as a toggle button.
function chip(api, option, { on, choose }) {
  const node = api.el("button", "a2-chip");
  node.type = "button";
  node.textContent = option.label;
  node.setAttribute("aria-pressed", on ? "true" : "false");
  node.classList.toggle("a2-chip-on", on);
  node.addEventListener("click", choose);
  return node;
}

//: One option of a ChoicePicker as a labelled checkbox, or a radio button where only one may be chosen.
function tick(api, option, { on, multiple, choose }) {
  const node = api.el("label", "a2-choice");
  const control = api.el("input", "a2-checkbox");
  control.type = multiple ? "checkbox" : "radio";
  control.name = api.domName;
  control.checked = on;
  control.addEventListener("change", choose);
  const caption = api.el("span", "a2-label");
  caption.textContent = option.label;
  node.append(control, caption);
  return node;
}

//: The HTML input type of each TextField variant; `longText` is a textarea.
const TEXT_TYPES = { shortText: "text", number: "number", obscured: "password" };

const INPUT_WIDGETS = {
  //: A button around ONE child, so its label can be any component.
  Button: (component, api) => {
    const node = api.el("button", `a2-button a2-button-${component.variant ?? "default"}`);
    node.type = "button";
    const child = api.child("child");
    if (child) node.append(child);
    node.addEventListener("click", () => api.act());
    return node;
  },

  //: Writes on every keystroke: `@checks` read the model, so a field that wrote on blur would show a stale
  //: verdict.
  TextField: (component, api) => {
    const path = api.pathOf("value");
    const long = component.variant === "longText";
    const control = api.el(long ? "textarea" : "input", "a2-input");
    if (!long) control.type = TEXT_TYPES[component.variant] ?? "text";
    control.value = api.text("value");
    const placeholder = api.text("placeholder");
    if (placeholder) control.placeholder = placeholder;
    if (!path) control.readOnly = true;
    else control.addEventListener("input", () => api.write(path, control.value));
    return field(api, control, { label: api.text("label") });
  },

  CheckBox: (component, api) => {
    const path = api.pathOf("value");
    const control = api.el("input", "a2-checkbox");
    control.type = "checkbox";
    control.checked = api.bool("value");
    if (!path) control.disabled = true;
    else control.addEventListener("change", () => api.write(path, control.checked));
    return field(api, control, { label: api.text("label") });
  },

  //: One or many of a list, as checkboxes or as chips. The value is a LIST even for a single choice, so an
  //: agent reads one shape. The filter's text is a way of looking, not an answer: it never enters the model.
  ChoicePicker: (component, api) => {
    const path = api.pathOf("value");
    const multiple = component.variant !== "mutuallyExclusive";
    const chips = component.displayStyle === "chips";
    const chosen = new Set(
      [api.prop("value")].flat().filter((v) => v !== undefined && v !== null).map(String));
    const choose = (value) => {
      if (!path) return;
      const was = chosen.has(value);
      if (!multiple) chosen.clear();
      if (multiple && was) chosen.delete(value);
      else chosen.add(value);
      api.write(path, [...chosen]);
    };
    const options = (Array.isArray(component.options) ? component.options : [])
      .map((option) => ({
        value: String(option.value ?? ""),
        label: asText(api.resolve(option.label ?? option.value)),
      }));
    const draw = chips ? chip : tick;
    const list = api.el("div", `a2-choices ${chips ? "a2-chips" : "a2-checks"}`);
    list.setAttribute("role", multiple ? "group" : "radiogroup");
    const fill = () => {
      const wanted = (api.memory.filter ?? "").toLowerCase();
      list.replaceChildren(...options
        .filter((option) => option.label.toLowerCase().includes(wanted))
        .map((option) => draw(api, option, {
          on: chosen.has(option.value), multiple, choose: () => choose(option.value) })));
    };

    const node = api.el("div", "a2-choicepicker");
    const label = api.text("label");
    if (label) {
      const caption = api.el("div", "a2-label");
      caption.textContent = label;
      node.append(caption);
    }
    if (component.filterable) {
      const search = api.el("input", "a2-input a2-filter");
      search.type = "search";
      search.placeholder = "Filter";
      search.value = api.memory.filter ?? "";
      search.addEventListener("input", () => { api.memory.filter = search.value; fill(); });
      node.append(search);
    }
    fill();
    node.append(list);
    const invalid = api.checkMessage();
    if (invalid) node.append(invalid);
    return node;
  },

  //: A range with its value beside it: a range input alone does not say what it is set to.
  Slider: (component, api) => {
    const path = api.pathOf("value");
    const control = api.el("input", "a2-slider");
    control.type = "range";
    control.min = String(component.min ?? 0);
    control.max = String(component.max ?? 100);
    if (component.steps) {
      const span = Number(control.max) - Number(control.min);
      control.step = String(span / Number(component.steps));
    }
    const value = api.prop("value");
    control.value = String(value ?? control.min);
    const readout = api.el("output", "a2-readout");
    readout.textContent = control.value;
    if (!path) control.disabled = true;
    else {
      control.addEventListener("input", () => {
        readout.textContent = control.value;
        api.write(path, Number(control.value));
      });
    }
    const row = api.el("div", "a2-sliderrow");
    row.append(control, readout);
    return field(api, row, { label: api.text("label") });
  },

  //: `enableDate` and `enableTime` choose the HTML type, and the value stays the string that type produces.
  DateTimeInput: (component, api) => {
    const path = api.pathOf("value");
    const date = component.enableDate !== false;
    const time = component.enableTime === true;
    const control = api.el("input", "a2-datetime");
    control.type = date && time ? "datetime-local" : (time ? "time" : "date");
    control.value = api.text("value");
    if (component.min) control.min = String(component.min);
    if (component.max) control.max = String(component.max);
    if (!path) control.readOnly = true;
    else control.addEventListener("change", () => api.write(path, control.value));
    return field(api, control, { label: api.text("label") });
  },
};

registerCatalog(BASIC_CATALOG_ID, { ...INPUT_WIDGETS, "@functions": callBasicFunction });
