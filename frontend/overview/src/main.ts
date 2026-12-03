import { mount } from "svelte";

import App from "./App.svelte";

const target = document.getElementById("overview-dashboard");

if (target) {
  mount(App, { target });
}
