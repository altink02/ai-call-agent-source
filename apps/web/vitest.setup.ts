import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// React Testing Library only auto-registers this cleanup when test globals are enabled;
// we keep globals off (explicit imports are clearer), so wire it up here. Without it every
// test would render on top of the previous test's DOM.
afterEach(() => {
  cleanup();
});
