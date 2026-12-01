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
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const sockets = [];
class FakeWebSocket {
    static OPEN = 1;
    static CLOSED = 3;
    constructor(url) {
        this.url = url;
        this.readyState = 0;
        this.sent = [];
        sockets.push(this);
    }
    open() {
        this.readyState = FakeWebSocket.OPEN;
        this.onopen?.();
    }
    send(value) { this.sent.push(JSON.parse(value)); }
    receive(message) { this.onmessage?.({ data: JSON.stringify(message) }); }
    close(code = 1000) {
        if (this.readyState === FakeWebSocket.CLOSED) return;
        this.readyState = FakeWebSocket.CLOSED;
        this.onclose?.({ code });
    }
}
globalThis.WebSocket = FakeWebSocket;

let vite;
let Game;
let Login;
let AuthContext;
let createRoot;

before(async () => {
    ({ createRoot } = await import("react-dom/client"));
    vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom" });
    ({ default: Game } = await vite.ssrLoadModule("/src/game/Game.jsx"));
    ({ default: Login } = await vite.ssrLoadModule("/src/pages/Login/LoginPage.jsx"));
    ({ AuthContext } = await vite.ssrLoadModule("/src/auth/auth-context.js"));
});

after(async () => {
    await vite?.close();
    dom.window.close();
});

async function renderGame() {
    sockets.length = 0;
    localStorage.setItem("token", "first-token");
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    let logouts = 0;
    await act(async () => {
        root.render(createElement(AuthContext.Provider, {
            value: { user: { id: 1, username: "alice" }, logout: () => { logouts += 1; } },
        }, createElement(MemoryRouter, { initialEntries: ["/game/7"] },
            createElement(Routes, null,
                createElement(Route, { path: "/game/:sessionId", element: createElement(Game) }),
                createElement(Route, { path: "/login", element: createElement(Login) })))));
    });
    return {
        container,
        get logouts() { return logouts; },
        socket: () => sockets.at(-1),
        unmount: async () => {
            await act(async () => root.unmount());
            container.remove();
            localStorage.clear();
        },
    };
}

test("unexpected closure clears stale state and reconnects with the current token", async () => {
    const ui = await renderGame();
    try {
        const first = ui.socket();
        assert.match(first.url, /\/ws\/7$/);
        await act(async () => first.open());
        assert.deepEqual(first.sent, [{ type: "join", token: "first-token" }]);
        await act(async () => first.receive({ type: "lobby_update", players: ["alice"], state: "running" }));
        assert.ok(ui.container.querySelector("input[aria-label='Terminal command']"));

        await act(async () => first.close(1006));
        assert.match(ui.container.querySelector(".session-connection-panel").textContent, /Connection lost/);
        assert.equal(ui.container.querySelector("input[aria-label='Terminal command']"), null);
        assert.doesNotMatch(ui.container.textContent, /Loading\.\.\./);

        localStorage.setItem("token", "refreshed-token");
        await act(async () => ui.container.querySelector(".session-connection-panel button").dispatchEvent(
            new window.MouseEvent("click", { bubbles: true })));
        const second = ui.socket();
        assert.notEqual(second, first);
        await act(async () => second.open());
        assert.deepEqual(second.sent, [{ type: "join", token: "refreshed-token" }]);
        await act(async () => second.receive({ type: "lobby_update", players: ["alice"], state: "finished" }));
        assert.match(ui.container.textContent, /Game complete/);
        assert.equal(ui.container.querySelector(".session-connection-panel"), null);
    } finally {
        await ui.unmount();
    }
});

test("finished SinglePlayer shows cumulative questions and rounds", async () => {
    const ui = await renderGame();
    try {
        await act(async () => ui.socket().receive({
            type: "lobby_update", state: "finished", players: ["alice"],
            gameData: {
                sessionName: "Grep practice", playType: "SinglePlayer",
                round: 2, rounds: 2, progress: { completed: 2, total: 5 },
                leaderboard: [{ playerID: "1", name: "alice", completed: 7 }],
            },
        }));
        const results = ui.container.querySelector(".game-results");
        assert.deepEqual(
            [...results.querySelectorAll(".results-stats > div")].map((stat) =>
                [stat.querySelector("strong").textContent, stat.querySelector("span").textContent]),
            [["7", "questions completed of 10"], ["2 / 2", "rounds played"]],
        );
        assert.ok(results.querySelector('a[href="/sessions"]'));
        assert.ok(results.querySelector('a[href="/session-create"]'));
    } finally {
        await ui.unmount();
    }
});

test("finished Versus shows standings, a winner, and ties with partial scores", async () => {
    const ui = await renderGame();
    try {
        const gameData = {
            sessionName: "Versus grep", playType: "Versus",
            round: 1, rounds: 1, progress: { completed: 3, total: 5 },
            leaderboard: [
                { playerID: "2", name: "bob", completed: 2 },
                { playerID: "1", name: "alice", completed: 3 },
            ],
        };
        await act(async () => ui.socket().receive({
            type: "lobby_update", state: "finished", players: ["alice", "bob"], gameData,
        }));
        let results = ui.container.querySelector(".game-results");
        assert.match(results.textContent, /Winner: alice/);
        assert.deepEqual(
            [...results.querySelectorAll(".results-player")].map((item) => item.textContent),
            ["alice", "bob"],
        );
        assert.match(results.textContent, /bob2 completed/);

        await act(async () => ui.socket().receive({
            type: "lobby_update", state: "finished", players: ["alice", "bob"],
            gameData: { ...gameData, leaderboard: gameData.leaderboard.map((entry) => ({ ...entry, completed: 3 })) },
        }));
        results = ui.container.querySelector(".game-results");
        assert.match(results.textContent, /Tie for first: bob and alice/);
        assert.deepEqual(
            [...results.querySelectorAll(".results-rank")].map((item) => item.textContent),
            ["#1", "#1"],
        );

        await act(async () => ui.socket().receive({
            type: "lobby_update", state: "finished", players: ["alice", "bob"],
            gameData: { ...gameData, leaderboard: gameData.leaderboard.map((entry) => ({ ...entry, completed: 0 })) },
        }));
        assert.match(ui.container.querySelector(".game-results").textContent, /No winner: no questions were completed/);

        await act(async () => ui.socket().receive({
            type: "lobby_update", state: "finished", players: ["alice"],
            gameData: { ...gameData, finishReason: "rounds_exhausted" },
        }));
        assert.match(ui.container.querySelector(".game-results").textContent, /Top score: alice/);
        assert.doesNotMatch(ui.container.querySelector(".game-results").textContent, /Winner:/);
    } finally {
        await ui.unmount();
    }
});

for (const [reason, expected] of [
    ["all_questions_completed", /All questions in the final round were completed/],
    ["time_expired", /The round timer expired/],
    ["rounds_exhausted", /The final round ended with some questions incomplete/],
]) {
    test(`finished screen explains ${reason} without revealing answers`, async () => {
        const ui = await renderGame();
        try {
            await act(async () => ui.socket().receive({
                type: "lobby_update", state: "finished", players: ["alice"],
                gameData: {
                    playType: "SinglePlayer", round: 1, rounds: 1,
                    finishReason: reason,
                    progress: { completed: 1, total: 2 },
                    leaderboard: [{ playerID: "1", completed: 1 }],
                    questions: [
                        { id: "q1", status: "completed", prompt: "SECRET_ANSWER_1", example: "SECRET_EXAMPLE_1" },
                        { id: "q2", status: "active", prompt: "SECRET_ANSWER_2", example: "SECRET_EXAMPLE_2" },
                    ],
                },
            }));
            const results = ui.container.querySelector(".game-results");
            assert.match(results.textContent, expected);
            assert.deepEqual(
                [...results.querySelectorAll(".results-question-list li")].map((item) => item.textContent),
                ["Question 1Completed", "Question 2To practice"],
            );
            assert.match(results.textContent, /1 completed · 1 to practice/);
            assert.doesNotMatch(ui.container.textContent, /SECRET_ANSWER|SECRET_EXAMPLE/);
            assert.equal(document.activeElement?.id, "results-title");
            assert.ok([...results.querySelectorAll(".results-actions a")].every((link) => link.tabIndex === 0));
        } finally {
            await ui.unmount();
        }
    });
}

test("initial failure offers retry instead of leaving Loading on screen", async () => {
    const ui = await renderGame();
    try {
        await act(async () => ui.socket().close(1006));
        assert.ok(ui.container.querySelector(".session-connection-panel button"));
        assert.doesNotMatch(ui.container.textContent, /Loading\.\.\./);
    } finally {
        await ui.unmount();
    }
});

test("intentional missing-session and auth closures do not offer reconnect", async () => {
    const missing = await renderGame();
    try {
        await act(async () => missing.socket().close(4404));
        assert.match(missing.container.textContent, /Session not found/);
        assert.equal(missing.container.querySelector(".session-connection-panel"), null);
    } finally {
        await missing.unmount();
    }

    const auth = await renderGame();
    try {
        await act(async () => auth.socket().close(4401));
        assert.equal(auth.logouts, 1);
        assert.equal(auth.container.querySelector(".session-connection-panel"), null);
        assert.match(auth.container.textContent, /Your sign-in is no longer valid. Sign in to reconnect./);
    } finally {
        await auth.unmount();
    }
});

test("permission and duplicate-tab closures keep their deliberate retry paths", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => ({ ok: true, json: async () => ({ name: "Private game", status: "pending" }) });
    const permission = await renderGame();
    try {
        await act(async () => permission.socket().close(4403));
        assert.match(permission.container.textContent, /waiting for host approval/);
        assert.equal(permission.container.querySelector(".session-connection-panel"), null);
        await act(async () => [...permission.container.querySelectorAll("button")]
            .find(button => button.textContent === "Try joining again")
            .dispatchEvent(new window.MouseEvent("click", { bubbles: true })));
        assert.equal(sockets.length, 2);
        assert.match(permission.container.textContent, /Reconnecting to session/);
    } finally {
        await permission.unmount();
        globalThis.fetch = originalFetch;
    }

    const conflict = await renderGame();
    try {
        await act(async () => conflict.socket().close(4409));
        assert.match(conflict.container.textContent, /already open in another tab/);
        assert.equal(conflict.container.querySelector(".session-connection-panel"), null);
        await act(async () => [...conflict.container.querySelectorAll("button")]
            .find(button => button.textContent === "Try joining again")
            .dispatchEvent(new window.MouseEvent("click", { bubbles: true })));
        assert.equal(sockets.length, 2);
        assert.match(conflict.container.textContent, /Reconnecting to session/);
    } finally {
        await conflict.unmount();
    }
});
