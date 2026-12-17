import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { JSDOM } from "jsdom";
import React, { act, createElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { createServer } from "vite";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/" });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.localStorage = dom.window.localStorage;
globalThis.MouseEvent = dom.window.MouseEvent;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
window.HTMLElement.prototype.attachEvent = () => {};
window.HTMLElement.prototype.detachEvent = () => {};

let vite;
let SessionCreation;
let AuthContext;
let createRoot;

before(async () => {
    ({ createRoot } = await import("react-dom/client"));
    vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom" });
    ({ default: SessionCreation } = await vite.ssrLoadModule("/src/pages/Session/SessionCreation.jsx"));
    ({ AuthContext } = await vite.ssrLoadModule("/src/auth/auth-context.js"));
});

after(async () => {
    await vite?.close();
    dom.window.close();
});

async function renderForm(fetcher = async () => ({ ok: true, json: async () => ({ session_id: 42 }) })) {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    globalThis.fetch = fetcher;
    localStorage.setItem("token", "token");
    await act(async () => root.render(createElement(AuthContext.Provider, { value: { user: { id: 7 }, logout() {} } },
        createElement(MemoryRouter, { initialEntries: ["/create"] },
            createElement(Routes, null,
                createElement(Route, { path: "/create", element: createElement(SessionCreation) }),
                createElement(Route, { path: "/game/:id", element: createElement("p", null, "Game opened") }),
            )))));
    const click = async element => act(async () => element.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    const button = text => {
        const found = [...container.querySelectorAll("button")].find(element => element.textContent.includes(text));
        assert.ok(found, `Missing button: ${text}`);
        return found;
    };
    const setInput = async (selector, value) => act(async () => {
        const input = container.querySelector(selector);
        input.focus();
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        setter.call(input, value);
        input.dispatchEvent(new window.Event("input", { bubbles: true }));
        input.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    return { container, click, button, setInput, unmount: async () => { await act(async () => root.unmount()); container.remove(); } };
}

test("command selection, per-command modes, and pool summary stay in sync", async () => {
    const ui = await renderForm();
    try {
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        const sed = ui.container.querySelector('[aria-label="sed command"]');
        assert.match(ui.container.textContent, /1\/13 commands selected/);
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(sed.querySelector('input[type="checkbox"]'));
        assert.equal(grep.querySelector('input[type="checkbox"]').checked, false);
        assert.equal(sed.querySelector('input[type="checkbox"]').checked, true);
        await ui.click(sed.querySelector(".command-expand"));
        await ui.click(ui.button("Select all SED modes"));
        assert.match(ui.container.textContent, /19 selected modes/);
        assert.match(ui.container.textContent, /Only some modes may appear in each round/);
        await ui.click(ui.button("Clear SED modes"));
        assert.match(ui.container.textContent, /0 selected modes/);
        await ui.click(ui.button("Select all commands"));
        assert.match(ui.container.textContent, /13\/13 commands selected/);
        await ui.click(ui.button("Clear all commands"));
        assert.match(ui.container.textContent, /0\/13 commands selected/);
    } finally { await ui.unmount(); }
});

test("mkdir parent-directory mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const mkdir = ui.container.querySelector('[aria-label="mkdir command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(mkdir.querySelector('input[type="checkbox"]'));
        await ui.click(mkdir.querySelector(".command-expand"));
        await ui.click(mkdir.querySelector(".option-row input"));
        await ui.setInput("#session-name", "Directory practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.mkdir, { selected: true, options: ["Create Parents"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("difficulty defaults to Easy and the host can submit Hard", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const select = ui.container.querySelector("#session-difficulty");
        assert.equal(select.value, "Easy");
        assert.deepEqual([...select.options].map(option => option.value), ["Easy", "Medium", "Hard"]);
        assert.match(ui.container.textContent, /Every question names the command/);
        await act(async () => {
            select.value = "Hard";
            select.dispatchEvent(new window.Event("change", { bubbles: true }));
        });
        assert.match(ui.container.textContent, /Questions describe the task without command names/);
        assert.match(ui.container.querySelector(".session-summary").textContent, /DifficultyHard/);
        await ui.setInput("#session-name", "Hard practice");
        await ui.click(ui.button("Create session"));
        assert.equal(payload.config.options.difficulty, "Hard");
    } finally { await ui.unmount(); }
});

test("rm recursive mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const rm = ui.container.querySelector('[aria-label="rm command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(rm.querySelector('input[type="checkbox"]'));
        await ui.click(rm.querySelector(".command-expand"));
        await ui.click(rm.querySelector(".option-row input"));
        await ui.setInput("#session-name", "Cleanup practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.rm, { selected: true, options: ["Remove Tree"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("pwd can be selected with its current-path question mode", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        await ui.setInput("#session-name", "Navigation practice");
        const pwd = ui.container.querySelector('[aria-label="pwd command"]');
        assert.ok(pwd);
        await ui.click(pwd.querySelector('input[type="checkbox"]'));
        await ui.click(pwd.querySelector(".command-expand"));
        await ui.click(pwd.querySelector('.option-row input[type="checkbox"]'));
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.pwd, {
            selected: true,
            options: ["Current Path"],
        });
    } finally { await ui.unmount(); }
});

test("cd relative-path mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const cd = ui.container.querySelector('[aria-label="cd command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(cd.querySelector('input[type="checkbox"]'));
        await ui.click(cd.querySelector(".command-expand"));
        await ui.click(cd.querySelector(".option-row input"));
        await ui.setInput("#session-name", "Navigation practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.cd, { selected: true, options: ["Relative Path"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("touch modification-time mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const touch = ui.container.querySelector('[aria-label="touch command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(touch.querySelector('input[type="checkbox"]'));
        await ui.click(touch.querySelector(".command-expand"));
        await ui.click(touch.querySelector(".option-row input"));
        await ui.setInput("#session-name", "File practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.touch, { selected: true, options: ["Update Modified Time"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("head first-bytes mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const head = ui.container.querySelector('[aria-label="head command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(head.querySelector('input[type="checkbox"]'));
        await ui.click(head.querySelector(".command-expand"));
        const bytes = [...head.querySelectorAll(".option-row")].find(row => row.textContent.includes("First Bytes"));
        await ui.click(bytes.querySelector("input"));
        await ui.setInput("#session-name", "Head practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.head, { selected: true, options: ["First Bytes"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("tail last-bytes mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const tail = ui.container.querySelector('[aria-label="tail command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(tail.querySelector('input[type="checkbox"]'));
        await ui.click(tail.querySelector(".command-expand"));
        const bytes = [...tail.querySelectorAll(".option-row")].find(row => row.textContent.includes("Last Bytes"));
        await ui.click(bytes.querySelector("input"));
        await ui.setInput("#session-name", "Tail practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.tail, { selected: true, options: ["Last Bytes"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("echo phrase mode is sent in session creation", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        const echo = ui.container.querySelector('[aria-label="echo command"]');
        const grep = ui.container.querySelector('[aria-label="grep command"]');
        await ui.click(grep.querySelector('input[type="checkbox"]'));
        await ui.click(echo.querySelector('input[type="checkbox"]'));
        await ui.click(echo.querySelector(".command-expand"));
        await ui.click(echo.querySelector(".option-row input"));
        await ui.setInput("#session-name", "Message practice");
        await ui.click(ui.button("Create session"));
        assert.deepEqual(payload.config.commands.echo, { selected: true, options: ["Phrase"] });
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});

test("validation appears beside name and command controls", async () => {
    const ui = await renderForm();
    try {
        await ui.click(ui.button("Create session"));
        assert.match(ui.container.querySelector("#session-name-error").textContent, /Enter a session name/);
        assert.equal(document.activeElement.id, "session-name");
        await ui.setInput("#session-name", "A round");
        await ui.click(ui.button("Clear all commands"));
        await ui.click(ui.button("Create session"));
        assert.match(ui.container.querySelector(".session-commands [role=alert]").textContent, /Select at least one command/);
    } finally { await ui.unmount(); }
});

test("rejected request preserves choices and shows server feedback", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: false, json: async () => ({ detail: "Session could not be saved" }) };
    });
    try {
        await ui.setInput("#session-name", "Practice");
        await ui.click(ui.container.querySelector('[aria-label="sed command"] input[type="checkbox"]'));
        await ui.click(ui.button("Create session"));
        assert.deepEqual(Object.keys(payload.config.commands).sort(), ["grep", "sed"]);
        assert.equal(payload.config.commands.sed.selected, true);
        assert.equal(ui.container.querySelector("#session-name").value, "Practice");
        assert.equal(ui.container.querySelector('[aria-label="sed command"] input[type="checkbox"]').checked, true);
        assert.match(ui.container.querySelector(".session-summary [role=alert]").textContent, /could not be saved/);
    } finally { await ui.unmount(); }
});

test("single player hides Versus controls and submits private visibility", async () => {
    let payload;
    const ui = await renderForm(async (_url, options) => {
        payload = JSON.parse(options.body);
        return { ok: true, json: async () => ({ session_id: 42 }) };
    });
    try {
        await ui.setInput("#session-name", "Solo");
        await act(async () => {
            const select = ui.container.querySelector("#session-play-type");
            select.value = "SinglePlayer";
            select.dispatchEvent(new window.Event("change", { bubbles: true }));
        });
        assert.equal(ui.container.querySelector("#session-visibility"), null);
        assert.equal(ui.container.querySelector("#session-time"), null);
        await ui.click(ui.button("Create session"));
        assert.equal(payload.config.visibility, "private");
        assert.match(ui.container.textContent, /Game opened/);
    } finally { await ui.unmount(); }
});
