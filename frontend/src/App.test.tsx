import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

/* ------------------------- fake Parivaar API ------------------------- */

const daysAgo = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString();

function seedState() {
  return {
    family: [
      { id: 1, name: "Mummy", relation: "Mother", language: "hi-IN", last_talked_at: daysAgo(3), created_at: daysAgo(30) },
      { id: 2, name: "Papa", relation: "Father", language: "mr-IN", last_talked_at: daysAgo(1), created_at: daysAgo(30) },
      { id: 3, name: "Dadi", relation: "Grandmother", language: "hi-IN", last_talked_at: daysAgo(7), created_at: daysAgo(30) },
      { id: 4, name: "Jivhesh", relation: "You", language: "en-IN", last_talked_at: daysAgo(0), created_at: daysAgo(30) },
    ],
    reminders: [] as Record<string, unknown>[],
    messages: [] as Record<string, unknown>[],
    nextId: 100,
  };
}

type State = ReturnType<typeof seedState>;

function installApi(state: State = seedState()) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(init.body as string) : {};
    const respond = (data: unknown, ok = true, status = 200) => ({
      ok,
      status,
      // Deep copy like a real HTTP response, so app state never aliases mock state
      json: async () => JSON.parse(JSON.stringify(data)),
    });

    if (url === "/api/family" && method === "GET") return respond(state.family);
    if (url === "/api/family" && method === "POST") {
      const member = { id: state.nextId++, last_talked_at: null, created_at: daysAgo(0), ...body };
      state.family.push(member);
      return respond(member, true, 201);
    }
    const talked = url.match(/^\/api\/family\/(\d+)\/talked$/);
    if (talked && method === "PATCH") {
      const member = state.family.find((m) => m.id === Number(talked[1]))!;
      member.last_talked_at = new Date().toISOString();
      return respond(member);
    }
    const delFamily = url.match(/^\/api\/family\/(\d+)$/);
    if (delFamily && method === "PATCH") {
      const member = state.family.find((m) => m.id === Number(delFamily[1]))!;
      Object.assign(member, body);
      return respond(member);
    }
    if (delFamily && method === "DELETE") {
      state.family = state.family.filter((m) => m.id !== Number(delFamily[1]));
      return respond({ deleted: true, id: Number(delFamily[1]) });
    }
    if (url === "/api/reminders" && method === "GET") return respond(state.reminders);
    if (url === "/api/reminders" && method === "POST") {
      const reminder = { id: state.nextId++, done: false, created_at: daysAgo(0), ...body };
      state.reminders.push(reminder);
      return respond(reminder, true, 201);
    }
    const patchReminder = url.match(/^\/api\/reminders\/(\d+)$/);
    if (patchReminder && method === "PATCH") {
      const reminder = state.reminders.find((r) => r.id === Number(patchReminder[1]))!;
      Object.assign(reminder, body);
      return respond(reminder);
    }
    if (patchReminder && method === "DELETE") {
      state.reminders = state.reminders.filter((r) => r.id !== Number(patchReminder[1]));
      return respond({ deleted: true, id: Number(patchReminder[1]) });
    }
    if (url === "/api/messages" && method === "GET") return respond(state.messages);
    if (url === "/api/messages" && method === "POST") {
      const message = { id: state.nextId++, created_at: daysAgo(0), ...body };
      state.messages.push(message);
      return respond(message, true, 201);
    }
    const delMessage = url.match(/^\/api\/messages\/(\d+)$/);
    if (delMessage && method === "DELETE") {
      state.messages = state.messages.filter((m) => m.id !== Number(delMessage[1]));
      return respond({ deleted: true, id: Number(delMessage[1]) });
    }
    if (url === "/api/intent" && method === "POST") {
      return respond({
        intent: "general_question",
        person_name: null,
        task: null,
        remind_at_iso: null,
        message_text: null,
        reply_text: "जी, मैंने सुन लिया।",
        needs_clarification: false,
        created: null,
        mock: true,
      });
    }
    if (url === "/api/speak") {
      return respond({ audio_base64: "AAAA", audio_format: "wav", mock: true });
    }
    return respond({ error: { code: "not_found", message: "not found" } }, false, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  class FakeAudio {
    play() {
      return Promise.resolve();
    }
  }
  vi.stubGlobal("Audio", FakeAudio);
  return { state, fetchMock };
}

beforeEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.location.hash = "";
  installApi();
});

describe("Parivaar home screen", () => {
  it("renders in Hindi by default with mic button and no triple labels", async () => {
    render(<App />);
    expect(screen.getAllByText(/परिवार/).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /बोलने के लिए दबाएँ/ })).toBeInTheDocument();
    expect(screen.getByText("नमस्ते!")).toBeInTheDocument();
    expect(screen.queryByText(/Last Call · Last Called/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Tap to speak/)).not.toBeInTheDocument();
    // Family loads from the API into the sidebar
    expect(await screen.findAllByText("मम्मी")).not.toHaveLength(0);
  });

  it("switches all labels to Marathi and English via the segmented control", async () => {
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getByRole("button", { name: "मराठी" }));
    expect(screen.getByText("नमस्कार!")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /बोलण्यासाठी दाबा/ })).toBeInTheDocument();
    expect(screen.queryByText("नमस्ते!")).not.toBeInTheDocument();
    expect(screen.getAllByText("आई").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "English" }));
    expect(screen.getByText("Hello!")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Tap to speak/ })).toBeInTheDocument();
    expect(screen.getByText(/Last spoke 7 days ago/)).toBeInTheDocument();
  });

  it("insight card targets the member spoken to longest ago and marking talked moves to the next", async () => {
    render(<App />);
    // Dadi (7 days) is older than Mummy (3 days)
    expect(await screen.findByText("दादी से ७ दिन से बात नहीं हुई")).toBeInTheDocument();
    expect(screen.getByText("आज का सुझाव")).toBeInTheDocument();
    expect(screen.getByText(/आखिरी कॉल/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /आज कॉल करें/ }));
    // After marking Dadi talked, Mummy (3 days) becomes the insight
    expect(await screen.findByText("मम्मी से ३ दिन से बात नहीं हुई")).toBeInTheDocument();
  });

  it("shows designed empty states for reminders and messages on home", async () => {
    render(<App />);
    expect(await screen.findByText("अभी कोई रिमाइंडर नहीं है")).toBeInTheDocument();
    expect(screen.getByText("अभी कोई संदेश नहीं है")).toBeInTheDocument();
  });

  it("shows a graceful error when microphone is denied", async () => {
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: vi.fn().mockRejectedValue(new Error("denied")),
      },
    });
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /बोलने के लिए दबाएँ/ }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/माइक नहीं मिला/),
    );
    expect(screen.getByRole("button", { name: /फिर कोशिश करें/ })).toBeInTheDocument();
  });

  it("shows the family circle and localized feature strip", async () => {
    render(<App />);
    for (const name of ["मम्मी", "पापा", "दादी", "जिव्हेश"]) {
      expect((await screen.findAllByText(name)).length).toBeGreaterThan(0);
    }
    expect(screen.getByText("बोलकर रिमाइंडर")).toBeInTheDocument();
    expect(screen.getByText("अपनी भाषा में जवाब")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "English" }));
    expect(screen.getByText("Reminders by voice")).toBeInTheDocument();
    expect(screen.getByText("Replies in your language")).toBeInTheDocument();
    expect(screen.queryByText("बोलकर रिमाइंडर")).not.toBeInTheDocument();
  });

  it("shows a friendly localized setup state instead of raw dev error when API key is missing", async () => {
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/transcribe") {
        return {
          ok: false,
          status: 503,
          json: async () => ({
            error: {
              code: "missing_api_key",
              message:
                "SARVAM_API_KEY is not set on the server. Add it to backend/.env, or set SARVAM_MOCK=1 to demo without a key.",
            },
          }),
        };
      }
      return original(url, init);
    });
    const track = { stop: vi.fn() };
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [track] }),
      },
    });
    class FakeRecorder {
      mimeType = "audio/webm";
      ondataavailable: ((e: { data: Blob }) => void) | null = null;
      onstop: (() => void) | null = null;
      start() { }
      stop() {
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", FakeRecorder);
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /बोलने के लिए दबाएँ/ }));
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: /सुन रहे हैं/ }).length).toBeGreaterThan(0),
    );
    fireEvent.click(screen.getAllByRole("button", { name: /सुन रहे हैं/ })[0]);
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/अभी सेटअप बाकी है/);
    expect(alert.textContent).not.toMatch(/SARVAM_API_KEY/);
    expect(alert.textContent).not.toMatch(/backend\/\.env/);
    expect(screen.getByRole("button", { name: /फिर कोशिश करें/ })).toBeInTheDocument();
  });

  it("shows sidebar nav, family person cards, and mobile bottom nav", async () => {
    render(<App />);
    expect(screen.getAllByRole("button", { name: /घर/ }).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByRole("button", { name: /रिमाइंडर/ }).length).toBeGreaterThanOrEqual(2);
    expect((await screen.findAllByText(/माँ · ३ दिन पहले/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/पिता · कल/).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /जल्दी बोलें/ })).toBeInTheDocument();
  });

  it("suggestion chip fills the composer and sending speaks the text", async () => {
    const { fetchMock } = installApi();
    render(<App />);
    fireEvent.click(
      screen.getByRole("button", { name: /मम्मी को कल सुबह ९ बजे दवाई याद दिलाना/ }),
    );
    const input = screen.getByLabelText(/बोलिए या लिखिए/) as HTMLInputElement;
    expect(input.value).toContain("मम्मी को कल सुबह");
    fireEvent.click(screen.getByRole("button", { name: /भेजें/ }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url]) => url === "/api/speak")).toBe(true),
    );
    const speakCall = fetchMock.mock.calls.find(([url]) => url === "/api/speak")!;
    expect(JSON.parse((speakCall[1] as RequestInit).body as string).language_code).toBe("hi-IN");
    await waitFor(() => expect(screen.getByText("आपने कहा")).toBeInTheDocument());
    expect(screen.getByText(/डेमो मोड/)).toBeInTheDocument();
  });
});

describe("Parivaar views and CRUD", () => {
  it("nav switches to Reminders view; add, toggle done, and delete a reminder", async () => {
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /रिमाइंडर/ })[0]);
    expect(await screen.findByText("नया रिमाइंडर जोड़ें")).toBeInTheDocument();
    expect(screen.queryByText("नमस्ते!")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/रिमाइंडर क्या है/), {
      target: { value: "दवाई लेना" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^जोड़ें$/ }));
    expect(await screen.findByText("दवाई लेना")).toBeInTheDocument();

    const checkbox = screen.getByRole("checkbox", { name: /दवाई लेना/ });
    expect(checkbox).toHaveAttribute("aria-checked", "false");
    fireEvent.click(checkbox);
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: /दवाई लेना/ })).toHaveAttribute(
        "aria-checked",
        "true",
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /हटाएँ: दवाई लेना/ }));
    expect(await screen.findByText("पक्का हटाएँ?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^हटाएँ$/ }));
    await waitFor(() => expect(screen.queryByText("दवाई लेना")).not.toBeInTheDocument());
    expect(screen.getByText("अभी कोई रिमाइंडर नहीं है")).toBeInTheDocument();
  });

  it("home reminders card shows real upcoming reminders", async () => {
    const state = seedState();
    state.reminders.push({
      id: 50,
      title: "शाम की सैर",
      person_id: 3,
      due_at: new Date(Date.now() + 86_400_000).toISOString(),
      done: false,
      created_at: daysAgo(0),
    });
    installApi(state);
    render(<App />);
    expect(await screen.findByText("शाम की सैर")).toBeInTheDocument();
    expect(screen.queryByText("अभी कोई रिमाइंडर नहीं है")).not.toBeInTheDocument();
  });

  it("Messages view: pick a person, send a message (spoken back), delete it", async () => {
    const { fetchMock } = installApi();
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);
    expect(await screen.findByText("किससे बात करनी है?")).toBeInTheDocument();

    // Default selected person is Mummy; switch to Papa via the person chip
    const papaChip = screen
      .getAllByRole("button", { name: /पापा/ })
      .find((b) => b.hasAttribute("aria-pressed"))!;
    fireEvent.click(papaChip);
    const input = screen.getByLabelText(/संदेश लिखिए/) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "मी रविवारी येईन" } });
    fireEvent.click(screen.getByRole("button", { name: /भेजें/ }));

    expect(await screen.findByText("मी रविवारी येईन")).toBeInTheDocument();
    // Spoken in Papa's language (mr-IN)
    await waitFor(() => {
      const speak = fetchMock.mock.calls.find(([url]) => url === "/api/speak");
      expect(speak).toBeTruthy();
      expect(JSON.parse((speak![1] as RequestInit).body as string).language_code).toBe("mr-IN");
    });

    fireEvent.click(screen.getByRole("button", { name: /हटाएँ: मी रविवारी येईन/ }));
    expect(await screen.findByText("पक्का हटाएँ?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^हटाएँ$/ }));
    await waitFor(() =>
      expect(screen.queryByText("मी रविवारी येईन")).not.toBeInTheDocument(),
    );
  });

  it("Family view: add a member, mark spoke today, remove with confirm", async () => {
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /परिवार/ })[0]);
    expect(await screen.findByText("परिवार में जोड़ें")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/^नाम$/), { target: { value: "Kaka" } });
    fireEvent.change(screen.getByLabelText(/^रिश्ता$/), { target: { value: "चाचा" } });
    fireEvent.click(screen.getByRole("button", { name: /^जोड़ें$/ }));
    expect((await screen.findAllByText("Kaka")).length).toBeGreaterThan(0);

    // Mark Mummy as spoke today from her card
    const mummyCard = screen
      .getAllByText("मम्मी")
      .map((el) => el.closest("li"))
      .find((li) => li && within(li).queryByRole("button", { name: /आज बात हुई/ }))!;
    const spokeBtn = within(mummyCard).getByRole("button", { name: /आज बात हुई/ });
    expect(spokeBtn).not.toBeDisabled();
    fireEvent.click(spokeBtn);
    await waitFor(() =>
      expect(within(mummyCard).getByRole("button", { name: /आज बात हुई/ })).toBeDisabled(),
    );

    // Remove Kaka with the two-step confirm
    fireEvent.click(screen.getByRole("button", { name: /हटाएँ: Kaka/ }));
    expect(await screen.findByText("पक्का हटाएँ?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^हटाएँ$/ }));
    await waitFor(() => expect(screen.queryAllByText("Kaka")).toHaveLength(0));
  });

  it("sidebar family card opens that person's message thread", async () => {
    render(<App />);
    await screen.findAllByText("पापा");
    const papaCard = screen
      .getAllByRole("button", { name: /पापा/ })
      .find((b) => b.textContent?.includes("पिता"))!;
    fireEvent.click(papaCard);
    expect(await screen.findByText("किससे बात करनी है?")).toBeInTheDocument();
    const activeChip = screen
      .getAllByRole("button", { name: /पापा/ })
      .find((b) => b.hasAttribute("aria-pressed"))!;
    expect(activeChip).toHaveAttribute("aria-pressed", "true");
  });
});

describe("Parivaar Day 2 — 105B intent flow", () => {
  it("transcript triggers intent, shows reply, and displays newly created reminder", async () => {
    const { state, fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/intent") {
        const reminder = {
          id: 901,
          title: "दवाई याद दिलाना",
          person_id: 1,
          due_at: new Date(Date.now() + 86_400_000).toISOString(),
          done: false,
          created_at: daysAgo(0),
        };
        state.reminders.push(reminder);
        return {
          ok: true,
          status: 200,
          json: async () => ({
            intent: "create_reminder",
            person_name: "Mummy",
            task: "दवाई याद दिलाना",
            remind_at_iso: reminder.due_at,
            message_text: null,
            reply_text: "जी, Mummy के लिए कल सुबह 9 बजे का रिमाइंडर लगा दिया है।",
            needs_clarification: false,
            created: { type: "reminder", id: 901 },
            mock: true,
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    const input = await screen.findByLabelText(/बोलिए या लिखिए/);
    fireEvent.change(input, { target: { value: "Mummy ko kal subah 9 baje dawai yaad dilana" } });
    fireEvent.click(screen.getByRole("button", { name: /भेजें/ }));

    expect(
      await screen.findByText("जी, Mummy के लिए कल सुबह 9 बजे का रिमाइंडर लगा दिया है।"),
    ).toBeInTheDocument();
    expect(screen.getByText("रिमाइंडर जुड़ गया")).toBeInTheDocument();
    expect(await screen.findByText("दवाई याद दिलाना")).toBeInTheDocument();

    const speakCall = fetchMock.mock.calls.find(([url]) => url === "/api/speak")!;
    expect(JSON.parse((speakCall[1] as RequestInit).body as string).text).toContain(
      "रिमाइंडर लगा दिया है",
    );
  });

  it("shows clarification question and creates nothing", async () => {
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/intent") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            intent: "create_reminder",
            person_name: null,
            task: "दवाई याद दिलाना",
            remind_at_iso: null,
            message_text: null,
            reply_text: "जी, किस समय याद दिलाना है? जैसे कल सुबह ९ बजे।",
            needs_clarification: true,
            created: null,
            mock: true,
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    const input = await screen.findByLabelText(/बोलिए या लिखिए/);
    fireEvent.change(input, { target: { value: "Kal dawai yaad dilana" } });
    fireEvent.click(screen.getByRole("button", { name: /भेजें/ }));

    expect(
      await screen.findByText("जी, किस समय याद दिलाना है? जैसे कल सुबह ९ बजे।"),
    ).toBeInTheDocument();
    expect(screen.getByText("थोड़ी और जानकारी चाहिए")).toBeInTheDocument();
    expect(screen.queryByText("रिमाइंडर जुड़ गया")).not.toBeInTheDocument();
    expect(screen.getByText("अभी कोई रिमाइंडर नहीं है")).toBeInTheDocument();
  });

  it("shows honest error state with retry when /api/intent fails", async () => {
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/intent") {
        return {
          ok: false,
          status: 502,
          json: async () => ({
            error: {
              code: "intent_failed",
              message: "Sarvam 105B intent failed (502).",
            },
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    const input = await screen.findByLabelText(/बोलिए या लिखिए/);
    fireEvent.change(input, { target: { value: "Mummy ko dawai yaad dilana" } });
    fireEvent.click(screen.getByRole("button", { name: /भेजें/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/कुछ गड़बड़ हो गई/);
    expect(screen.getByRole("button", { name: /फिर कोशिश करें/ })).toBeInTheDocument();
  });
});

describe("Parivaar Day 3 — Mayura translation & Reply Bridge", () => {
  it("shows original message, English translation, and Mayura label", async () => {
    const state = seedState();
    state.messages.push({
      id: 77,
      person_id: 1,
      body: "मम्मी ने कहा है कि रविवार को घर पर पूजा है, तुम समय पर आ जाना",
      language: "hi-IN",
      direction: "in",
      translated_text: "Mom said there is a puja at home on Sunday, please come on time.",
      translated_from: "hi-IN",
      created_at: daysAgo(0),
    });
    installApi(state);
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);

    expect(
      await screen.findByText("मम्मी ने कहा है कि रविवार को घर पर पूजा है, तुम समय पर आ जाना"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Mom said there is a puja at home on Sunday, please come on time."),
    ).toBeInTheDocument();
    expect(screen.getByText("Mayura द्वारा अनुवादित")).toBeInTheDocument();
  });

  it("outgoing message bubbles show translation + Mayura label or Translate button when null", async () => {
    const state = seedState();
    state.messages.push(
      {
        id: 91,
        person_id: 1,
        body: "मी संध्याकाळी येतो",
        language: "mr-IN",
        direction: "out",
        translated_text: "I am coming in the evening.",
        translated_from: "mr-IN",
        created_at: daysAgo(0),
      },
      {
        id: 92,
        person_id: 1,
        body: "मला चहा पाहिजे",
        language: "en-IN",
        direction: "out",
        translated_text: null,
        translated_from: null,
        created_at: daysAgo(0),
      },
    );
    installApi(state);
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);

    const translatedText = await screen.findByText("मी संध्याकाळी येतो");
    const translatedLi = translatedText.closest("li")!;
    expect(within(translatedLi).getByText("I am coming in the evening.")).toBeInTheDocument();
    expect(within(translatedLi).getByText("Mayura द्वारा अनुवादित")).toBeInTheDocument();

    const untranslatedText = await screen.findByText("मला चहा पाहिजे");
    const untranslatedLi = untranslatedText.closest("li")!;
    expect(
      within(untranslatedLi).getByRole("button", { name: /^अनुवाद करें$/ }),
    ).toBeInTheDocument();
  });

  it("Translate button handles error + retry and displays translation", async () => {
    const state = seedState();
    state.messages.push({
      id: 88,
      person_id: 1,
      body: "आई म्हणाली की उद्या सकाळी लवकर फोन कर",
      language: "mr-IN",
      direction: "in",
      translated_text: null,
      translated_from: null,
      created_at: daysAgo(0),
    });
    const { fetchMock } = installApi(state);
    const original = fetchMock.getMockImplementation()!;
    let attempts = 0;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/messages/88/translate" && init?.method === "POST") {
        attempts += 1;
        if (attempts === 1) {
          return {
            ok: false,
            status: 502,
            json: async () => ({
              error: { code: "translate_failed", message: "Mayura failed" },
            }),
          };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ...state.messages[0],
            translated_text: "Mom said to call early tomorrow morning.",
            translated_from: "mr-IN",
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);
    const msgText = await screen.findByText("आई म्हणाली की उद्या सकाळी लवकर फोन कर");
    const msgLi = msgText.closest("li")!;
    const translateBtn = within(msgLi).getByRole("button", { name: /^अनुवाद करें$/ });
    fireEvent.click(translateBtn);

    // First attempt fails honestly with retry
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/अनुवाद नहीं हो पाया/);
    fireEvent.click(within(alert).getByRole("button", { name: /फिर कोशिश करें/ }));

    expect(
      await screen.findByText("Mom said to call early tomorrow morning."),
    ).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it("Reply Bridge translates English to Marathi and speaks via Bulbul", async () => {
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/translate" && init?.method === "POST") {
        const body = JSON.parse(init.body as string);
        expect(body.source_language).toBe("en-IN");
        expect(body.target_language).toBe("mr-IN");
        return {
          ok: true,
          status: 200,
          json: async () => ({
            translated_text: "मी रविवार संध्याकाळपर्यंत घरी पोहोचेन, काळजी करू नका.",
            source_language: "en-IN",
            target_language: "mr-IN",
            mock: true,
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);

    const bridgeInput = await screen.findByLabelText(/Reply Bridge/);
    fireEvent.change(bridgeInput, {
      target: { value: "I will reach home by Sunday evening, don't worry" },
    });
    // Default target in bridge is mr-IN
    const bridgeForm = bridgeInput.closest("form")!;
    fireEvent.click(within(bridgeForm).getByRole("button", { name: /अनुवाद करें/ }));

    expect(
      await screen.findByText("मी रविवार संध्याकाळपर्यंत घरी पोहोचेन, काळजी करू नका."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /बोलकर सुनें/ }));
    await waitFor(() => {
      const speakCall = fetchMock.mock.calls.find(([url]) => url === "/api/speak");
      expect(speakCall).toBeTruthy();
      const payload = JSON.parse((speakCall![1] as RequestInit).body as string);
      expect(payload.text).toBe("मी रविवार संध्याकाळपर्यंत घरी पोहोचेन, काळजी करू नका.");
      expect(payload.language_code).toBe("mr-IN");
    });
  });
});

describe("Parivaar Day 4 — Clean demo seed & upcoming separation", () => {
  it("hides past reminders from Home upcoming card and separates them in Reminders view", async () => {
    const state = seedState();
    state.reminders.push(
      {
        id: 201,
        title: "पुरानी बात",
        person_id: 1,
        due_at: new Date(Date.now() - 86_400_000).toISOString(),
        done: false,
        created_at: daysAgo(2),
      },
      {
        id: 202,
        title: "कल सुबह वॉक",
        person_id: 2,
        due_at: new Date(Date.now() + 86_400_000).toISOString(),
        done: false,
        created_at: daysAgo(0),
      },
    );
    installApi(state);
    render(<App />);

    // Home upcoming card shows ONLY future reminder, never past reminder
    expect(await screen.findByText("कल सुबह वॉक")).toBeInTheDocument();
    expect(screen.queryByText("पुरानी बात")).not.toBeInTheDocument();

    // Reminders view separates Upcoming vs Past / Done clearly
    fireEvent.click(screen.getAllByRole("button", { name: /रिमाइंडर/ })[0]);
    expect(await screen.findByText("आने वाले रिमाइंडर")).toBeInTheDocument();
    expect(screen.getByText("पिछले / पूरे हुए")).toBeInTheDocument();
    expect(screen.getByText("कल सुबह वॉक")).toBeInTheDocument();
    expect(screen.getByText("पुरानी बात")).toBeInTheDocument();
  });

  it("renders honest warm empty states when reminders and messages are empty", async () => {
    installApi(seedState());
    render(<App />);
    expect(await screen.findByText("अभी कोई रिमाइंडर नहीं है")).toBeInTheDocument();
    expect(screen.getByText("अभी कोई संदेश नहीं है")).toBeInTheDocument();
  });

  it("Reply Bridge Speak button shows honest error + retry if audio playback fails", async () => {
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/translate" && init?.method === "POST") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            translated_text: "मी चष्मा आणतो",
            source_language: "en-IN",
            target_language: "mr-IN",
            mock: true,
          }),
        };
      }
      if (url === "/api/speak" && init?.method === "POST") {
        return {
          ok: false,
          status: 502,
          json: async () => ({ error: { code: "tts_failed", message: "TTS failed" } }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);

    const bridgeInput = await screen.findByLabelText(/Reply Bridge/);
    fireEvent.change(bridgeInput, { target: { value: "I will bring your reading glasses" } });
    fireEvent.click(within(bridgeInput.closest("form")!).getByRole("button", { name: /अनुवाद करें/ }));
    expect(await screen.findByText("मी चष्मा आणतो")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /बोलकर सुनें/ }));
    expect(await screen.findByText(/आवाज़ चल नहीं पाई/)).toBeInTheDocument();
  });

  it("persists language and home draft across remount and handles invalid hash route", async () => {
    window.location.hash = "#/bad-route";
    const { unmount } = render(<App />);
    expect(await screen.findByText("यह पेज नहीं मिला")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /घर वापस जाएँ/ }));
    expect(await screen.findByText("नमस्ते!")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "English" }));
    const input = screen.getByLabelText(/Speak or type/) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Remember milk tomorrow" } });
    unmount();

    render(<App />);
    expect(await screen.findByText("Hello!")).toBeInTheDocument();
    expect((screen.getByLabelText(/Speak or type/) as HTMLInputElement).value).toBe(
      "Remember milk tomorrow",
    );
  });

  it("Reply Bridge clears stale translation when source text is edited or cleared", async () => {
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/translate" && init?.method === "POST") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            translated_text: "मी वेळेवर पोहोचेन",
            source_language: "en-IN",
            target_language: "mr-IN",
            mock: true,
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);
    const bridgeInput = await screen.findByLabelText(/Reply Bridge/);
    fireEvent.change(bridgeInput, { target: { value: "I will reach on time" } });
    fireEvent.click(within(bridgeInput.closest("form")!).getByRole("button", { name: /अनुवाद करें/ }));
    expect(await screen.findByText("मी वेळेवर पोहोचेन")).toBeInTheDocument();

    // Editing source clears stale translation and hides/disables Speak
    fireEvent.change(bridgeInput, { target: { value: "I will reach late" } });
    expect(screen.queryByText("मी वेळेवर पोहोचेन")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /बोलकर सुनें/ })).not.toBeInTheDocument();
  });

  it("shows distinct mic permission denied error, inline edit, search filter, and self delete protection", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockRejectedValue(Object.assign(new Error("denied"), { name: "NotAllowedError" })),
      },
    });
    const state = seedState();
    state.reminders.push({
      id: 301,
      title: "शाम की सैर",
      person_id: 2,
      due_at: new Date(Date.now() + 86_400_000).toISOString(),
      done: false,
      created_at: daysAgo(0),
    });
    installApi(state);

    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getByRole("button", { name: /बोलने के लिए दबाएँ/ }));
    expect(await screen.findByText(/माइक की अनुमति बंद है/)).toBeInTheDocument();

    // Reminders: select change does not clear title, search filters, inline edit saves
    fireEvent.click(screen.getAllByRole("button", { name: /रिमाइंडर/ })[0]);
    const titleInput = (await screen.findByLabelText(/रिमाइंडर क्या है/)) as HTMLInputElement;
    fireEvent.change(titleInput, { target: { value: "दूध लाना" } });
    fireEvent.change(screen.getByLabelText(/किसके लिए/), { target: { value: "1" } });
    expect(titleInput.value).toBe("दूध लाना");

    fireEvent.change(screen.getByLabelText(/रिमाइंडर खोजें/), { target: { value: "zzz" } });
    expect(await screen.findByText("कुछ नहीं मिला।")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /साफ़ करें/ }));
    fireEvent.click(screen.getByRole("button", { name: /बदलें: शाम की सैर/ }));
    const editInput = screen.getAllByLabelText(/रिमाइंडर क्या है/)[1] as HTMLInputElement;
    fireEvent.change(editInput, { target: { value: "सुबह की सैर" } });
    fireEvent.click(screen.getByRole("button", { name: /^सहेजें$/ }));
    expect(await screen.findByText("सुबह की सैर")).toBeInTheDocument();

    // Family: self member (Jivhesh) cannot be deleted, language badge visible, inline edit works
    fireEvent.click(screen.getAllByRole("button", { name: /परिवार/ })[0]);
    await screen.findAllByText("जिव्हेश");
    expect(screen.queryByRole("button", { name: /हटाएँ: जिव्हेश/ })).not.toBeInTheDocument();
    expect(screen.getAllByText("मराठी").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /बदलें: पापा/ }));
    const editName = screen.getByDisplayValue("Papa") as HTMLInputElement;
    fireEvent.change(editName, { target: { value: "Papa Ji" } });
    fireEvent.click(screen.getByRole("button", { name: /^सहेजें$/ }));
    expect((await screen.findAllByText("Papa Ji")).length).toBeGreaterThan(0);
  });

  it("skips Mayura translation label on EN->EN rows", async () => {
    const state = seedState();
    state.messages.push({
      id: 401,
      person_id: 1,
      body: "Hello Mom, reaching home soon.",
      language: "en-IN",
      direction: "out",
      translated_text: "Hello Mom, reaching home soon.",
      translated_from: "en-IN",
      created_at: daysAgo(0),
    });
    installApi(state);
    render(<App />);
    await screen.findAllByText("मम्मी");
    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);
    expect(await screen.findByText("Hello Mom, reaching home soon.")).toBeInTheDocument();
    expect(screen.queryByText(/Mayura द्वारा अनुवादित/)).not.toBeInTheDocument();
  });

  it("shows warm empty-family cards with Add Family action and Everyone label on orphaned reminders", async () => {
    const state = {
      family: [
        { id: 4, name: "Jivhesh", relation: "You", language: "en-IN", last_talked_at: daysAgo(0), created_at: daysAgo(30) },
      ],
      reminders: [
        {
          id: 501,
          title: "बिजली का बिल",
          person_id: null,
          due_at: new Date(Date.now() + 86_400_000).toISOString(),
          done: false,
          created_at: daysAgo(0),
        },
      ],
      messages: [],
      nextId: 600,
    };
    installApi(state);
    render(<App />);
    expect(await screen.findByText("अभी परिवार का कोई सदस्य नहीं है")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /परिवार जोड़ें/ })).toBeInTheDocument();
    expect(screen.getByText(/सभी के लिए/)).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: /संदेश/ })[0]);
    expect(await screen.findByText(/संदेश लिखने के लिए पहले परिवार में किसी का नाम जोड़ें/)).toBeInTheDocument();
  });

  it("shows localized inline duplicate family error immediately on add and edit", async () => {
    installApi(seedState());
    render(<App />);
    await screen.findAllByText("मम्मी");

    // Check English inline duplicate message
    fireEvent.click(screen.getByRole("button", { name: "English" }));
    fireEvent.click(screen.getAllByRole("button", { name: /Family/ })[0]);
    const nameInput = await screen.findByLabelText(/Name/);
    fireEvent.change(nameInput, { target: { value: "mummy" } });
    expect(await screen.findByRole("alert")).toHaveTextContent(/mummy is already in your family list/i);

    fireEvent.change(screen.getByLabelText(/Relation/), { target: { value: "Mother" } });
    fireEvent.click(screen.getByRole("button", { name: /^Add$/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/mummy is already in your family list/i);

    // Check Marathi localization for duplicate family message
    fireEvent.click(screen.getByRole("button", { name: "मराठी" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/आधीपासून कुटुंबाच्या यादीत आहेत/);

    // Check inline edit duplicate warning
    fireEvent.click(screen.getByRole("button", { name: /बदला: बाबा/ }));
    const editInput = screen.getByDisplayValue("Papa");
    fireEvent.change(editInput, { target: { value: "Mummy" } });
    expect(screen.getAllByRole("alert").some((el) => el.textContent?.includes("आधीपासून कुटुंबाच्या यादीत आहेत"))).toBe(true);
  });

  it("renders mic permission denied banner right below the orb status pill before the composer", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockRejectedValue(Object.assign(new Error("denied"), { name: "NotAllowedError" })),
      },
    });
    installApi(seedState());
    render(<App />);
    await screen.findAllByText("मम्मी");

    fireEvent.click(screen.getByRole("button", { name: /बोलने के लिए दबाएँ/ }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/माइक की अनुमति बंद है/);
    const composer = screen.getByLabelText(/बोलिए या लिखिए/);
    // Error banner must appear strictly BEFORE the composer in DOM order
    expect(alert.compareDocumentPosition(composer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("warns on family delete, cascades local items, hides orphan messages, and never submits on select change", async () => {
    const state = seedState();
    state.reminders.push(
      {
        id: 701,
        title: "मम्मी की दवाई",
        person_id: 1,
        due_at: new Date(Date.now() + 86_400_000).toISOString(),
        done: false,
        created_at: daysAgo(0),
      },
      {
        id: 702,
        title: "सभी का बिल",
        person_id: null,
        due_at: new Date(Date.now() + 86_400_000).toISOString(),
        done: false,
        created_at: daysAgo(0),
      },
    );
    state.messages.push(
      {
        id: 801,
        person_id: 1,
        body: "मम्मी का संदेश",
        language: "hi-IN",
        direction: "in",
        created_at: daysAgo(0),
      },
      {
        id: 802,
        person_id: 9999,
        body: "हटाए गए सदस्य का संदेश",
        language: "hi-IN",
        direction: "in",
        created_at: daysAgo(0),
      },
    );
    const { fetchMock } = installApi(state);
    render(<App />);

    // Home Latest Messages must NEVER show blank-sender orphan (person_id 9999)
    expect(await screen.findByText("मम्मी का संदेश")).toBeInTheDocument();
    expect(screen.queryByText("हटाए गए सदस्य का संदेश")).not.toBeInTheDocument();

    // Family view: changing language/relation never submits POST /api/family
    fireEvent.click(screen.getAllByRole("button", { name: /परिवार/ })[0]);
    const nameInput = await screen.findByLabelText(/नाम/);
    const addForm = nameInput.closest("form")!;
    fireEvent.change(nameInput, { target: { value: "Kaka" } });
    fireEvent.change(within(addForm).getByLabelText(/रिश्ता/), { target: { value: "Uncle" } });
    fireEvent.change(within(addForm).getByLabelText(/भाषा/), { target: { value: "mr-IN" } });
    const postFamilyCalls = fetchMock.mock.calls.filter(
      ([url, init]) => url === "/api/family" && (init as RequestInit | undefined)?.method === "POST",
    );
    expect(postFamilyCalls).toHaveLength(0);
    expect((nameInput as HTMLInputElement).value).toBe("Kaka");

    // Delete warning + local cascade removal (keeps unassigned Everyone reminder!)
    fireEvent.click(screen.getByRole("button", { name: /हटाएँ: मम्मी/ }));
    expect(await screen.findByText("इनके सभी रिमाइंडर और संदेश भी हट जाएँगे।")).toBeInTheDocument();
    const confirmGroup = screen.getByRole("group", { name: /पक्का हटाएँ\?: मम्मी/ });
    fireEvent.click(within(confirmGroup).getByRole("button", { name: /^हटाएँ$/ }));

    fireEvent.click(screen.getAllByRole("button", { name: /घर/ })[0]);
    await waitFor(() => {
      expect(screen.queryByText("मम्मी की दवाई")).not.toBeInTheDocument();
      expect(screen.queryByText("मम्मी का संदेश")).not.toBeInTheDocument();
    });
    expect(screen.getByText("सभी का बिल")).toBeInTheDocument();
  });

  it("caches repeated reply TTS calls so second replay makes no extra /api/speak request", async () => {
    const { clearTtsCache } = await import("./lib/api");
    clearTtsCache();
    const { fetchMock } = installApi();
    const original = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/intent") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            intent: "ask_last_called",
            person_name: "Dadi",
            task: null,
            remind_at_iso: null,
            message_text: null,
            reply_text: "आज Dadi को कॉल कीजिए, उनसे 7 दिन पहले बात हुई थी।",
            needs_clarification: false,
            created: null,
            mock: true,
          }),
        };
      }
      return original(url, init);
    });

    render(<App />);
    const input = await screen.findByLabelText(/बोलिए या लिखिए/);
    fireEvent.change(input, { target: { value: "Aaj kise call karna hai?" } });
    fireEvent.click(screen.getByRole("button", { name: /भेजें/ }));
    expect(
      await screen.findByText("आज Dadi को कॉल कीजिए, उनसे 7 दिन पहले बात हुई थी।"),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([u]) => u === "/api/speak")).toHaveLength(1);
    });

    // Trigger replay for the exact same reply — must hit cache!
    const replayBtn = await screen.findByRole("button", { name: /जवाब सुनें|आवाज़ चल रही है/ });
    fireEvent.click(replayBtn);
    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([u]) => u === "/api/speak")).toHaveLength(1);
    });
  });
});
