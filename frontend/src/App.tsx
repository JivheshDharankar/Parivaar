import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import {
  ApiError,
  createFamilyMember,
  createMessage,
  createReminder,
  deleteFamilyMember,
  deleteMessage,
  deleteReminder,
  fetchFamily,
  fetchMessages,
  fetchReminders,
  markTalked,
  parseIntent,
  patchReminder,
  playBase64Audio,
  speakText,
  speakTextCached,
  transcribeAudio,
  translateMessage,
  translateText,
  updateFamilyMember,
  updateReminder,
  type FamilyMember,
  type FamilyMessage,
  type Reminder,
} from "./lib/api";

type Phase = "idle" | "recording" | "thinking" | "done" | "error";
type UiLang = "hi" | "mr" | "en";
type ErrorKind = "mic" | "mic_denied" | "setup" | "generic";
type SectionId = "home" | "reminders" | "messages" | "family";
interface AppError {
  kind: ErrorKind;
  detail?: string;
}

const VALID_SECTIONS: SectionId[] = ["home", "reminders", "messages", "family"];
const STORAGE_KEYS = {
  lang: "parivaar_lang",
  view: "parivaar_view",
  homeDraft: "parivaar_draft_home",
  msgDraft: "parivaar_draft_msg",
  bridgeDraft: "parivaar_draft_bridge",
} as const;

function readStorage(key: string): string {
  try {
    return window.localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function writeStorage(key: string, value: string): void {
  try {
    if (value) {
      window.localStorage.setItem(key, value);
    } else {
      window.localStorage.removeItem(key);
    }
  } catch {
    // Ignore storage quota/privacy failures
  }
}

function parseHashRoute(): { view: SectionId; notFound: boolean } {
  if (typeof window === "undefined") return { view: "home", notFound: false };
  const raw = window.location.hash.replace(/^#\/?/, "").split("?")[0].trim().toLowerCase();
  if (!raw) {
    const saved = readStorage(STORAGE_KEYS.view);
    if (VALID_SECTIONS.includes(saved as SectionId)) {
      return { view: saved as SectionId, notFound: false };
    }
    return { view: "home", notFound: false };
  }
  if (VALID_SECTIONS.includes(raw as SectionId)) {
    return { view: raw as SectionId, notFound: false };
  }
  return { view: "home", notFound: true };
}

function toDatetimeLocalValue(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return defaultDueValue();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function langBadgeLabel(code: string): string {
  if (code.startsWith("mr")) return "मराठी";
  if (code.startsWith("en")) return "English";
  return "हिन्दी";
}

const LANG_CODE: Record<UiLang, string> = { hi: "hi-IN", mr: "mr-IN", en: "en-IN" };
const LOCALE: Record<UiLang, string> = { hi: "hi-IN", mr: "mr-IN", en: "en-IN" };

const STRINGS = {
  hi: {
    brandSub: "परिवार के लिए आवाज़ सहायक",
    nav: { home: "घर", reminders: "रिमाइंडर", messages: "संदेश", family: "परिवार" },
    greeting: "नमस्ते!",
    helpLine: "आज मैं आपकी क्या मदद करूँ?",
    greetingSub: "बोलिए या लिखिए — रिमाइंडर, संदेश, या बस अपनों से जुड़ने की बात, आपकी अपनी भाषा में।",
    tapToSpeak: "बोलने के लिए दबाएँ",
    listening: "सुन रहे हैं… रोकने के लिए फिर दबाएँ",
    thinking: "समझ रहे हैं…",
    heardYou: "सुन लिया! नीचे देखें।",
    composerPlaceholder: "बोलिए या लिखिए…",
    composerMic: "माइक से बोलें",
    quickMic: "जल्दी बोलें",
    send: "भेजें",
    trySaying: "ऐसे बोलकर देखें",
    chips: [
      "मम्मी को कल सुबह ९ बजे दवाई याद दिलाना",
      "पापा को संदेश भेजो — मैं रविवार को आऊँगा",
      "आज किसे कॉल करना है?",
    ],
    youSaid: "आपने कहा",
    replyLabel: "परिवार",
    replyText: "ठीक है, मैंने सुन लिया।",
    listenReply: "जवाब सुनें",
    audioPreparing: "आवाज़ तैयार हो रही है…",
    audioPlaying: "आवाज़ चल रही है…",
    reminderSavedBadge: "रिमाइंडर जुड़ गया",
    messageSavedBadge: "संदेश जुड़ गया",
    clarifyBadge: "थोड़ी और जानकारी चाहिए",
    mockBadge: "डेमो मोड — लाइव आवाज़ के लिए Sarvam API key जोड़ें",
    micError: "माइक नहीं मिला। कृपया माइक की अनुमति दें और फिर कोशिश करें।",
    micDenied: "माइक की अनुमति बंद है। ब्राउज़र सेटिंग में माइक चालू करें और फिर कोशिश करें।",
    stopRecording: "रोकें",
    edit: "बदलें",
    save: "सहेजें",
    searchRemindersPh: "रिमाइंडर खोजें…",
    searchMessagesPh: "संदेश खोजें…",
    noMatches: "कुछ नहीं मिला।",
    clear: "साफ़ करें",
    pastTimeWarn: "कृपया आने वाला समय चुनें। पुराना समय नहीं लग सकता।",
    duplicateFamilyMsg: "पहले से परिवार की सूची में हैं।",
    familyEmptyTitle: "अभी परिवार का कोई सदस्य नहीं है",
    familyEmptySub: "कॉल सुझाव, संदेश और रिमाइंडर के लिए पहले अपनों का नाम जोड़ें।",
    addFamilyCta: "परिवार जोड़ें",
    noFamilyMessages: "संदेश लिखने के लिए पहले परिवार में किसी का नाम जोड़ें।",
    notFoundTitle: "यह पेज नहीं मिला",
    notFoundSub: "शायद पता गलत है। चलिए वापस घर चलते हैं।",
    goHome: "घर वापस जाएँ",
    errorTitle: "कुछ गड़बड़ हो गई",
    errorSub: "कोई बात नहीं — एक बार फिर कोशिश करें।",
    setupTitle: "अभी सेटअप बाकी है",
    setupSub:
      "लाइव आवाज़ चालू करने के लिए एक छोटा सेटअप बाकी है। परिवार के किसी सदस्य से कहें, वे दो मिनट में कर देंगे।",
    retry: "फिर कोशिश करें",
    insightLabel: "आज का सुझाव",
    insightSub: "एक छोटी सी कॉल उनका दिन बना देगी। आज बात कर लीजिए?",
    insightAllGood: "सबसे बात हो गई है",
    insightAllGoodSub: "आज परिवार के सभी लोगों से बात हो चुकी है। बहुत बढ़िया!",
    lastCalled: "आखिरी कॉल",
    callToday: "आज कॉल करें",
    calledToday: "आज बात हो गई",
    familyCircle: "मेरा परिवार",
    you: "आप",
    reminders: "रिमाइंडर",
    remindersEmpty: "अभी कोई रिमाइंडर नहीं है",
    remindersEmptySub: "बोलकर पहला रिमाइंडर बनाएँ — जैसे, “कल सुबह दवाई याद दिलाना।”",
    messages: "परिवार के संदेश",
    messagesEmpty: "अभी कोई संदेश नहीं है",
    messagesEmptySub: "परिवार के लिए आवाज़ संदेश छोड़ें, हम उनकी भाषा में पहुँचाएँगे।",
    features: [
      { title: "बोलकर रिमाइंडर", sub: "दवाई, सैर, बिल — बस बोलिए, हम याद दिलाएँगे।" },
      { title: "परिवार के संदेश", sub: "आपकी आवाज़, उनके पास — उनकी भाषा में।" },
      { title: "अपनी भाषा में जवाब", sub: "हिन्दी, मराठी या अंग्रेज़ी — जैसे आप बोलते हैं।" },
    ],
    footer: "Sarvam AI द्वारा संचालित · Saaras · Sarvam 105B · Mayura · Bulbul · Call Family More",
    translatedByMayura: "Mayura द्वारा अनुवादित",
    translateBtn: "अनुवाद करें",
    translating: "अनुवाद हो रहा है…",
    translateFailed: "अनुवाद नहीं हो पाया। फिर कोशिश करें।",
    replyBridgeTitle: "जवाब अनुवाद (Reply Bridge)",
    replyBridgeSub: "अंग्रेज़ी में लिखें, हिन्दी या मराठी में अनुवाद करें और सुनें।",
    replyBridgePh: "जैसे — I will reach home by Sunday evening",
    replyBridgeLang: "किस भाषा में?",
    replyBridgeTranslate: "अनुवाद करें",
    replyBridgeSpeak: "बोलकर सुनें",
    replyBridgeLoading: "आवाज़ बन रही है…",
    replyBridgePlaying: "चल रहा है…",
    replyBridgeSpeakError: "आवाज़ चल नहीं पाई। फिर कोशिश करें।",
    replyBridgeNote: "केवल पूर्वावलोकन — परिवार कोई असली कॉल या संदेश नहीं भेजता।",
    loading: "लोड हो रहा है…",
    loadError: "जानकारी नहीं मिल पाई। सर्वर चालू है या नहीं, देखकर फिर कोशिश करें।",
    addReminder: "नया रिमाइंडर जोड़ें",
    reminderTitle: "रिमाइंडर क्या है?",
    reminderTitlePh: "जैसे — दवाई लेना",
    forWhom: "किसके लिए?",
    everyone: "सभी के लिए",
    when: "कब?",
    add: "जोड़ें",
    delete: "हटाएँ",
    markDone: "हो गया",
    viewAll: "सभी देखें",
    upcoming: "आने वाले रिमाइंडर",
    pastOrDone: "पिछले / पूरे हुए",
    latestMessages: "ताज़ा संदेश",
    addMember: "परिवार में जोड़ें",
    memberName: "नाम",
    memberNamePh: "जैसे — काका",
    relation: "रिश्ता",
    relationPh: "जैसे — चाचा",
    language: "भाषा",
    remove: "हटाएँ",
    confirmRemove: "पक्का हटाएँ?",
    confirmRemoveWarn: "इनके सभी रिमाइंडर और संदेश भी हट जाएँगे।",
    cancel: "रहने दें",
    spokeToday: "आज बात हुई",
    messagePh: "संदेश लिखिए…",
    sendTo: "को संदेश भेजें",
    noThread: "अभी इस बातचीत में कोई संदेश नहीं है। पहला संदेश भेजिए!",
    choosePerson: "किससे बात करनी है?",
  },
  mr: {
    brandSub: "कुटुंबासाठी आवाज सहाय्यक",
    nav: { home: "घर", reminders: "रिमाइंडर", messages: "संदेश", family: "कुटुंब" },
    greeting: "नमस्कार!",
    helpLine: "आज मी तुम्हाला काय मदत करू?",
    greetingSub: "बोला किंवा लिहा — रिमाइंडर, संदेश, किंवा आपल्या माणसांशी जोडलेले राहणं, तुमच्या स्वतःच्या भाषेत.",
    tapToSpeak: "बोलण्यासाठी दाबा",
    listening: "ऐकत आहोत… थांबवण्यासाठी पुन्हा दाबा",
    thinking: "समजून घेत आहोत…",
    heardYou: "ऐकलं! खाली पहा.",
    composerPlaceholder: "बोला किंवा लिहा…",
    composerMic: "माइकने बोला",
    quickMic: "लगेच बोला",
    send: "पाठवा",
    trySaying: "असं बोलून पहा",
    chips: [
      "आईला उद्या सकाळी ९ वाजता औषधाची आठवण कर",
      "बाबांना संदेश पाठव — मी रविवारी येईन",
      "आज कोणाला कॉल करायचा आहे?",
    ],
    youSaid: "तुम्ही म्हणालात",
    replyLabel: "परिवार",
    replyText: "ठीक आहे, मी ऐकलं.",
    listenReply: "उत्तर ऐका",
    audioPreparing: "आवाज तयार होत आहे…",
    audioPlaying: "आवाज सुरू आहे…",
    reminderSavedBadge: "रिमाइंडर जोडलं",
    messageSavedBadge: "संदेश जोडला",
    clarifyBadge: "थोडी अधिक माहिती हवी आहे",
    mockBadge: "डेमो मोड — लाइव्ह आवाजासाठी Sarvam API key जोडा",
    micError: "माइक मिळाला नाही. कृपया माइकची परवानगी द्या आणि पुन्हा प्रयत्न करा.",
    micDenied: "माइकची परवानगी बंद आहे. ब्राउझर सेटिंगमध्ये माइक सुरू करा आणि पुन्हा प्रयत्न करा.",
    stopRecording: "थांबवा",
    edit: "बदला",
    save: "जतन करा",
    searchRemindersPh: "रिमाइंडर शोधा…",
    searchMessagesPh: "संदेश शोधा…",
    noMatches: "काही सापडले नाही.",
    clear: "साफ करा",
    pastTimeWarn: "कृपया पुढची वेळ निवडा. जुनी वेळ लावता येत नाही.",
    duplicateFamilyMsg: "आधीपासून कुटुंबाच्या यादीत आहेत.",
    familyEmptyTitle: "अद्याप कुटुंबातील सदस्य जोडलेला नाही",
    familyEmptySub: "कॉल सल्ला, संदेश आणि रिमाइंडरसाठी आधी आपल्या माणसांचं नाव जोडा.",
    addFamilyCta: "कुटुंब जोडा",
    noFamilyMessages: "संदेश लिहिण्यासाठी आधी कुटुंबात कोणाचं तरी नाव जोडा.",
    notFoundTitle: "हे पान सापडले नाही",
    notFoundSub: "कदाचित पत्ता चुकला आहे. चला परत घरी जाऊया.",
    goHome: "घरी परत जा",
    errorTitle: "काहीतरी चुकलं",
    errorSub: "काही हरकत नाही — पुन्हा एकदा प्रयत्न करा.",
    setupTitle: "सेटअप अजून बाकी आहे",
    setupSub:
      "लाइव्ह आवाज सुरू करण्यासाठी एक छोटा सेटअप बाकी आहे. कुटुंबातील कोणाला सांगा, ते दोन मिनिटांत करतील.",
    retry: "पुन्हा प्रयत्न करा",
    insightLabel: "आजचा सल्ला",
    insightSub: "एक छोटासा कॉल त्यांचा दिवस बनवेल. आज बोलून घ्या?",
    insightAllGood: "सर्वांशी बोलणं झालं आहे",
    insightAllGoodSub: "आज कुटुंबातील सर्वांशी बोलणं झालं आहे. खूप छान!",
    lastCalled: "शेवटचा कॉल",
    callToday: "आज कॉल करा",
    calledToday: "आज बोलणं झालं",
    familyCircle: "माझं कुटुंब",
    you: "तुम्ही",
    reminders: "रिमाइंडर",
    remindersEmpty: "अद्याप एकही रिमाइंडर नाही",
    remindersEmptySub: "बोलून पहिला रिमाइंडर बनवा — जसं, “उद्या सकाळी औषधाची आठवण कर.”",
    messages: "कुटुंबाचे संदेश",
    messagesEmpty: "अद्याप एकही संदेश नाही",
    messagesEmptySub: "कुटुंबासाठी आवाज संदेश ठेवा, आम्ही त्यांच्या भाषेत पोहोचवू.",
    features: [
      { title: "बोलून रिमाइंडर", sub: "औषध, फिरणं, बिल — फक्त बोला, आम्ही आठवण करू." },
      { title: "कुटुंबाचे संदेश", sub: "तुमचा आवाज, त्यांच्यापर्यंत — त्यांच्या भाषेत." },
      { title: "स्वतःच्या भाषेत उत्तर", sub: "हिंदी, मराठी किंवा इंग्रजी — जसं तुम्ही बोलता." },
    ],
    footer: "Sarvam AI द्वारे संचालित · Saaras · Sarvam 105B · Mayura · Bulbul · Call Family More",
    translatedByMayura: "Mayura द्वारे भाषांतरित",
    translateBtn: "भाषांतर करा",
    translating: "भाषांतर होत आहे…",
    translateFailed: "भाषांतर झाले नाही. पुन्हा प्रयत्न करा.",
    replyBridgeTitle: "उत्तर भाषांतर (Reply Bridge)",
    replyBridgeSub: "इंग्रजीत लिहा, हिंदी किंवा मराठीत भाषांतर करा आणि ऐका.",
    replyBridgePh: "जसं — I will reach home by Sunday evening",
    replyBridgeLang: "कोणत्या भाषेत?",
    replyBridgeTranslate: "भाषांतर करा",
    replyBridgeSpeak: "बोलून ऐका",
    replyBridgeLoading: "आवाज तयार होत आहे…",
    replyBridgePlaying: "सुरू आहे…",
    replyBridgeSpeakError: "आवाज सुरू होऊ शकला नाही. पुन्हा प्रयत्न करा.",
    replyBridgeNote: "फक्त पूर्वावलोकन — परिवार कोणताही खरा कॉल किंवा संदेश पाठवत नाही.",
    loading: "लोड होत आहे…",
    loadError: "माहिती मिळाली नाही. सर्व्हर सुरू आहे का पहा आणि पुन्हा प्रयत्न करा.",
    addReminder: "नवीन रिमाइंडर जोडा",
    reminderTitle: "रिमाइंडर काय आहे?",
    reminderTitlePh: "जसं — औषध घेणं",
    forWhom: "कोणासाठी?",
    everyone: "सर्वांसाठी",
    when: "कधी?",
    add: "जोडा",
    delete: "काढा",
    markDone: "झालं",
    viewAll: "सर्व पहा",
    upcoming: "येणारे रिमाइंडर",
    pastOrDone: "मागील / पूर्ण",
    latestMessages: "ताजे संदेश",
    addMember: "कुटुंबात जोडा",
    memberName: "नाव",
    memberNamePh: "जसं — काका",
    relation: "नातं",
    relationPh: "जसं — काका",
    language: "भाषा",
    remove: "काढा",
    confirmRemove: "नक्की काढायचं?",
    confirmRemoveWarn: "त्यांचे सर्व रिमाइंडर आणि संदेशही काढले जातील.",
    cancel: "राहू द्या",
    spokeToday: "आज बोलणं झालं",
    messagePh: "संदेश लिहा…",
    sendTo: "यांना संदेश पाठवा",
    noThread: "या संभाषणात अद्याप संदेश नाही. पहिला संदेश पाठवा!",
    choosePerson: "कोणाशी बोलायचं आहे?",
  },
  en: {
    brandSub: "Voice assistant for family",
    nav: { home: "Home", reminders: "Reminders", messages: "Messages", family: "Family" },
    greeting: "Hello!",
    helpLine: "How can I help you today?",
    greetingSub: "Speak or type — a reminder, a message, or staying close to your people, in your own language.",
    tapToSpeak: "Tap to speak",
    listening: "Listening… tap again to stop",
    thinking: "Understanding…",
    heardYou: "Got it! See below.",
    composerPlaceholder: "Speak or type…",
    composerMic: "Speak with microphone",
    quickMic: "Quick speak",
    send: "Send",
    trySaying: "Try saying",
    chips: [
      "Remind Mom to take her medicine tomorrow at 9 am",
      "Send Dad a message — I will come on Sunday",
      "Who should I call today?",
    ],
    youSaid: "You said",
    replyLabel: "Parivaar",
    replyText: "Okay, I heard you.",
    listenReply: "Listen to reply",
    audioPreparing: "Preparing voice…",
    audioPlaying: "Playing reply…",
    reminderSavedBadge: "Reminder added",
    messageSavedBadge: "Message saved",
    clarifyBadge: "Need a bit more info",
    mockBadge: "Demo mode — add a Sarvam API key for live voice",
    micError: "Microphone not available. Please allow microphone access and try again.",
    micDenied: "Microphone permission was denied. Allow mic access in your browser settings and try again.",
    stopRecording: "Stop",
    edit: "Edit",
    save: "Save",
    searchRemindersPh: "Search reminders…",
    searchMessagesPh: "Search messages…",
    noMatches: "No matching items.",
    clear: "Clear",
    pastTimeWarn: "Please choose a future date and time.",
    duplicateFamilyMsg: "is already in your family list.",
    familyEmptyTitle: "No family members added yet",
    familyEmptySub: "Add your parents or family first to get call nudges, messages, and reminders.",
    addFamilyCta: "Add family member",
    noFamilyMessages: "Add a family member first to start saving messages.",
    notFoundTitle: "Page not found",
    notFoundSub: "That link doesn't exist in Parivaar. Let's head back home.",
    goHome: "Go home",
    errorTitle: "Something went wrong",
    errorSub: "No worries — please try once more.",
    setupTitle: "Setup is almost done",
    setupSub:
      "One small setup step is left before live voice works. Ask a family member — it takes two minutes.",
    retry: "Try again",
    insightLabel: "Today's insight",
    insightSub: "A short call will make her day. Talk to her today?",
    insightAllGood: "You've spoken to everyone",
    insightAllGoodSub: "You've talked to the whole family today. Lovely!",
    lastCalled: "Last called",
    callToday: "Call today",
    calledToday: "Spoke today",
    familyCircle: "My family",
    you: "You",
    reminders: "Reminders",
    remindersEmpty: "No reminders yet",
    remindersEmptySub: "Create your first by voice — like “Remind me about medicine tomorrow morning.”",
    messages: "Family messages",
    messagesEmpty: "No messages yet",
    messagesEmptySub: "Leave a voice message for family, we will deliver it in their language.",
    features: [
      { title: "Reminders by voice", sub: "Medicine, walks, bills — just say it, we will remind you." },
      { title: "Family messages", sub: "Your voice, delivered to them — in their language." },
      { title: "Replies in your language", sub: "Hindi, Marathi or English — just like you speak." },
    ],
    footer: "Powered by Sarvam AI · Saaras · Sarvam 105B · Mayura · Bulbul · Call Family More",
    translatedByMayura: "Translated by Mayura",
    translateBtn: "Translate",
    translating: "Translating…",
    translateFailed: "Translation failed. Please try again.",
    replyBridgeTitle: "Reply Bridge",
    replyBridgeSub: "Type a reply in English, translate to Hindi or Marathi, and hear it spoken.",
    replyBridgePh: "e.g. I will reach home by Sunday evening",
    replyBridgeLang: "Translate to",
    replyBridgeTranslate: "Translate",
    replyBridgeSpeak: "Speak",
    replyBridgeLoading: "Loading audio…",
    replyBridgePlaying: "Playing…",
    replyBridgeSpeakError: "Couldn't play audio. Please try again.",
    replyBridgeNote: "Preview only — Parivaar does not send real messages or place calls.",
    loading: "Loading…",
    loadError: "Couldn't load your family info. Check the server is running and try again.",
    addReminder: "Add a reminder",
    reminderTitle: "What should we remind?",
    reminderTitlePh: "e.g. Take medicine",
    forWhom: "For whom?",
    everyone: "Everyone",
    when: "When?",
    add: "Add",
    delete: "Delete",
    markDone: "Done",
    viewAll: "View all",
    upcoming: "Upcoming reminders",
    pastOrDone: "Past / Done",
    latestMessages: "Latest messages",
    addMember: "Add to family",
    memberName: "Name",
    memberNamePh: "e.g. Kaka",
    relation: "Relation",
    relationPh: "e.g. Uncle",
    language: "Language",
    remove: "Remove",
    confirmRemove: "Remove for sure?",
    confirmRemoveWarn: "Their reminders and messages will also be removed.",
    cancel: "Keep",
    spokeToday: "Spoke today",
    messagePh: "Write a message…",
    sendTo: "Send a message to",
    noThread: "No messages in this conversation yet. Send the first one!",
    choosePerson: "Who do you want to talk to?",
  },
} as const;

const LANG_OPTIONS: { id: UiLang; label: string }[] = [
  { id: "hi", label: "हिन्दी" },
  { id: "mr", label: "मराठी" },
  { id: "en", label: "English" },
];

const AVATAR_GRADIENTS = [
  "from-[#f0762e] to-[#c2410c]",
  "from-[#0b5d4e] to-[#2fbf9b]",
  "from-[#b45309] to-[#f5a623]",
  "from-[#3b5cf6] to-[#0b5d4e]",
  "from-[#e14b7a] to-[#7c3aed]",
  "from-[#0891b2] to-[#0b5d4e]",
];

/* Seeded members get localized names/relations; custom members show as entered. */
const NAME_I18N: Record<string, Record<UiLang, string>> = {
  Mummy: { hi: "मम्मी", mr: "आई", en: "Mummy" },
  Papa: { hi: "पापा", mr: "बाबा", en: "Papa" },
  Dadi: { hi: "दादी", mr: "आजी", en: "Dadi" },
  Jivhesh: { hi: "जिव्हेश", mr: "जिव्हेश", en: "Jivhesh" },
};
const RELATION_I18N: Record<string, Record<UiLang, string>> = {
  Mother: { hi: "माँ", mr: "आई", en: "Mother" },
  Father: { hi: "पिता", mr: "वडील", en: "Father" },
  Grandmother: { hi: "दादी", mr: "आजी", en: "Grandmother" },
  You: { hi: "आप", mr: "तुम्ही", en: "You" },
};

const displayName = (m: FamilyMember, lang: UiLang) => NAME_I18N[m.name]?.[lang] ?? m.name;
const displayRelation = (m: FamilyMember, lang: UiLang) =>
  RELATION_I18N[m.relation]?.[lang] ?? m.relation;

function graphemes(text: string): string[] {
  if (typeof Intl !== "undefined" && "Segmenter" in Intl) {
    const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
    return Array.from(seg.segment(text), (s) => s.segment);
  }
  return Array.from(text);
}

function getAvatarLabel(member: FamilyMember, family: FamilyMember[], lang: UiLang): string {
  const name = displayName(member, lang).trim();
  const parts = graphemes(name);
  if (parts.length <= 1) return name;
  const first = parts[0];
  const hasCollision = family.some(
    (other) => other.id !== member.id && graphemes(displayName(other, lang).trim())[0] === first,
  );
  return hasCollision ? parts.slice(0, 2).join("") : first;
}

const DEVANAGARI_DIGITS = ["०", "१", "२", "३", "४", "५", "६", "७", "८", "९"];
const num = (n: number, lang: UiLang) =>
  lang === "en" ? String(n) : String(n).replace(/\d/g, (d) => DEVANAGARI_DIGITS[Number(d)]);

function daysSince(iso: string | null): number | null {
  if (!iso) return null;
  const then = new Date(iso);
  const startOf = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((startOf(new Date()) - startOf(then)) / 86_400_000);
}

function lastTalkedLabel(iso: string | null, lang: UiLang): string {
  const days = daysSince(iso);
  if (days === null) return { hi: "अभी बात नहीं हुई", mr: "अद्याप बोलणं नाही", en: "Not spoken yet" }[lang];
  if (days <= 0) return { hi: "आज", mr: "आज", en: "Today" }[lang];
  if (days === 1) return { hi: "कल", mr: "काल", en: "Yesterday" }[lang];
  if (days === 7) return { hi: "१ हफ़्ते पहले", mr: "१ आठवड्यापूर्वी", en: "1 week ago" }[lang];
  if (days % 7 === 0)
    return {
      hi: `${num(days / 7, lang)} हफ़्ते पहले`,
      mr: `${num(days / 7, lang)} आठवड्यांपूर्वी`,
      en: `${days / 7} weeks ago`,
    }[lang];
  return {
    hi: `${num(days, lang)} दिन पहले`,
    mr: `${num(days, lang)} दिवसांपूर्वी`,
    en: `${days} days ago`,
  }[lang];
}

function insightTitle(name: string, days: number | null, lang: UiLang): string {
  if (days === null)
    return {
      hi: `${name} से अभी तक बात नहीं हुई`,
      mr: `${name} यांच्याशी अद्याप बोलणं झालं नाही`,
      en: `You haven't spoken to ${name} yet`,
    }[lang];
  return {
    hi: `${name} से ${num(days, lang)} दिन से बात नहीं हुई`,
    mr: `${name} यांच्याशी ${num(days, lang)} दिवसांपासून बोलणं झालं नाही`,
    en: `You haven't spoken to ${name} in ${days} day${days === 1 ? "" : "s"}`,
  }[lang];
}

function lastSpokePhrase(iso: string | null, lang: UiLang): string {
  const days = daysSince(iso);
  if (days === null)
    return { hi: "अभी बात नहीं हुई", mr: "अद्याप बोलणं नाही", en: "Not spoken yet" }[lang];
  if (days <= 0) return { hi: "आज बात हुई", mr: "आज बोलणं झालं", en: "Spoke today" }[lang];
  if (days === 1)
    return { hi: "कल बात हुई थी", mr: "काल बोलणं झालं", en: "Last spoke yesterday" }[lang];
  return {
    hi: `${num(days, lang)} दिन पहले बात हुई थी`,
    mr: `${num(days, lang)} दिवसांपूर्वी बोलणं झालं`,
    en: `Last spoke ${days} days ago`,
  }[lang];
}

function formatDue(iso: string, lang: UiLang): string {
  return new Intl.DateTimeFormat(LOCALE[lang], {
    timeZone: "Asia/Kolkata",
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(iso));
}

function defaultDueValue(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(9, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/* ---------- Inline SVG icons ---------- */
type IconProps = { className?: string };
const base = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.9,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  viewBox: "0 0 24 24",
  "aria-hidden": true,
} as const;

function LogoMark({ className = "h-10 w-10" }: IconProps) {
  const gradId = useId();
  return (
    <svg viewBox="0 0 40 40" className={className} aria-hidden>
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="40" y2="40">
          <stop offset="0%" stopColor="#f5a623" />
          <stop offset="100%" stopColor="#f0762e" />
        </linearGradient>
      </defs>
      <rect width="40" height="40" rx="13" fill={`url(#${gradId})`} />
      <path d="M11 19.5 20 11l9 8.5" fill="none" stroke="#fff7ea" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M14.5 18.5V28a1.5 1.5 0 0 0 1.5 1.5h8A1.5 1.5 0 0 0 25.5 28v-9.5" fill="none" stroke="#fff7ea" strokeWidth="2.6" strokeLinecap="round" />
      <circle cx="20" cy="23.5" r="2.6" fill="#0b5d4e" />
    </svg>
  );
}
function MicIcon({ className = "h-10 w-10" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <rect x="9" y="3" width="6" height="11" rx="3" fill="currentColor" stroke="none" />
      <path d="M5.5 11.5a6.5 6.5 0 0 0 13 0" />
      <path d="M12 18v3" />
    </svg>
  );
}
function HomeIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="m4 11 8-7 8 7" />
      <path d="M6.5 9.5V20h11V9.5" />
    </svg>
  );
}
function PhoneIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M5 4h4l1.5 4.5L8 10a12 12 0 0 0 6 6l1.5-2.5L20 15v4a2 2 0 0 1-2.2 2A17.5 17.5 0 0 1 3 6.2 2 2 0 0 1 5 4Z" />
    </svg>
  );
}
function BellIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 3h-15L6 16Z" />
      <path d="M10 21a2.2 2.2 0 0 0 4 0" />
    </svg>
  );
}
function MessageIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M21 12a8 8 0 0 1-8 8H4l2.3-2.9A8 8 0 1 1 21 12Z" />
      <path d="M8.5 11h.01M12 11h.01M15.5 11h.01" strokeWidth={2.6} />
    </svg>
  );
}
function UsersIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <circle cx="9" cy="8.5" r="3.5" />
      <path d="M3.5 20a5.5 5.5 0 0 1 11 0" />
      <path d="M15.5 5.6a3.5 3.5 0 0 1 0 5.8M17.8 14.9a5.5 5.5 0 0 1 2.7 5.1" />
    </svg>
  );
}
function GlobeIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <circle cx="12" cy="12" r="9" />
      <path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" />
    </svg>
  );
}
function SparkIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M12 3l1.9 5.6L19.5 10l-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.4L12 3Z" />
      <path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2Z" />
    </svg>
  );
}
function SendIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M21 3 10.5 13.5M21 3l-6.8 18-3.7-7.5L3 9.8 21 3Z" />
    </svg>
  );
}
function PlayIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M8 5.5v13l11-6.5-11-6.5Z" fill="currentColor" stroke="none" />
    </svg>
  );
}
function CheckIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="m4.5 12.5 5 5 10-11" strokeWidth={2.4} />
    </svg>
  );
}
function AlertIcon({ className = "h-6 w-6" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5V13" strokeWidth={2.2} />
      <path d="M12 16.5h.01" strokeWidth={2.6} />
    </svg>
  );
}
function SpinnerIcon({ className = "h-10 w-10" }: IconProps) {
  return (
    <svg {...base} className={`${className} spin-soft`}>
      <path d="M12 3a9 9 0 1 0 9 9" strokeWidth={2.4} />
    </svg>
  );
}
function Waveform() {
  const delays = ["0s", "0.12s", "0.24s", "0.12s", "0s"];
  const heights = ["h-5", "h-9", "h-12", "h-9", "h-5"];
  return (
    <span className="flex items-center gap-1.5" aria-hidden>
      {delays.map((d, i) => (
        <span key={i} className={`wave-bar w-1.5 rounded-full bg-white ${heights[i]}`} style={{ animationDelay: d }} />
      ))}
    </span>
  );
}

const FEATURE_ICONS = [BellIcon, MessageIcon, GlobeIcon];
const FEATURE_ICON_GRADIENTS = [
  "from-amber-glow to-saffron shadow-saffron/35",
  "from-pine-deep to-pine shadow-pine/30",
  "from-[#5b6cf0] to-[#9b51e0] shadow-[#5b6cf0]/30",
];
const eyebrowCls = (lang: UiLang) =>
  lang === "en"
    ? "text-xs font-bold uppercase tracking-widest"
    : "text-sm font-bold tracking-normal";
const NAV_ICONS: Record<SectionId, (p: IconProps) => React.ReactNode> = {
  home: HomeIcon,
  reminders: BellIcon,
  messages: MessageIcon,
  family: UsersIcon,
};
const NAV_IDS: SectionId[] = ["home", "reminders", "messages", "family"];

/* --------------------------------- App --------------------------------- */

export default function App() {
  const [uiLang, setUiLang] = useState<UiLang>(() => {
    const saved = readStorage(STORAGE_KEYS.lang);
    return saved === "mr" || saved === "en" || saved === "hi" ? saved : "hi";
  });
  const initialRoute = useMemo(() => parseHashRoute(), []);
  const [view, setView] = useState<SectionId>(initialRoute.view);
  const [notFound, setNotFound] = useState(initialRoute.notFound);
  const [phase, setPhase] = useState<Phase>("idle");
  const [transcript, setTranscript] = useState("");
  const [replyText, setReplyText] = useState("");
  const [intentCreated, setIntentCreated] = useState<{
    type: "reminder" | "message";
    id: number;
  } | null>(null);
  const [intentClarify, setIntentClarify] = useState(false);
  const [audioState, setAudioState] = useState<"idle" | "preparing" | "playing" | "ready" | "error">("idle");
  const [language, setLanguage] = useState("hi-IN");
  const [error, setError] = useState<AppError | null>(null);
  const [mock, setMock] = useState(false);
  const [composer, setComposer] = useState(() => readStorage(STORAGE_KEYS.homeDraft));

  const [family, setFamily] = useState<FamilyMember[]>([]);
  const [reminders, setReminders] = useState<Reminder[]>([]);
  const [messages, setMessages] = useState<FamilyMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [selectedPersonId, setSelectedPersonId] = useState<number | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const composerRef = useRef<HTMLInputElement | null>(null);

  const t = STRINGS[uiLang];
  const recording = phase === "recording";
  const busy = phase === "thinking";

  const statusText = recording
    ? t.listening
    : busy
      ? t.thinking
      : phase === "done"
        ? t.heardYou
        : t.tapToSpeak;

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [fam, rem, msg] = await Promise.all([
        fetchFamily(),
        fetchReminders(),
        fetchMessages(),
      ]);
      setFamily(fam);
      setReminders(rem);
      setMessages(msg);
      setLoadError(false);
      setSelectedPersonId((prev) =>
        prev !== null && fam.some((m) => m.id === prev)
          ? prev
          : (fam.find((m) => m.relation !== "You")?.id ?? fam[0]?.id ?? null),
      );
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const memberById = useCallback(
    (id: number | null) => family.find((m) => m.id === id) ?? null,
    [family],
  );

  /* Insight = family member (not You) spoken to longest ago. */
  const insightMember = useMemo(() => {
    const candidates = family.filter((m) => m.relation !== "You");
    if (candidates.length === 0) return null;
    return [...candidates].sort((a, b) => {
      const da = daysSince(a.last_talked_at);
      const db = daysSince(b.last_talked_at);
      if (da === null) return -1;
      if (db === null) return 1;
      return db - da;
    })[0];
  }, [family]);
  const insightDays = insightMember ? daysSince(insightMember.last_talked_at) : null;
  const insightNeedsCall = insightMember !== null && (insightDays === null || insightDays >= 1);

  const upcomingReminders = useMemo(() => {
    const nowMs = Date.now();
    return reminders
      .filter((r) => !r.done && +new Date(r.due_at) >= nowMs)
      .sort((a, b) => +new Date(a.due_at) - +new Date(b.due_at));
  }, [reminders]);
  const familyIds = useMemo(() => new Set(family.map((m) => m.id)), [family]);
  const latestMessages = useMemo(
    () =>
      messages
        .filter((m) => familyIds.has(m.person_id))
        .sort((a, b) => b.id - a.id)
        .slice(0, 3),
    [messages, familyIds],
  );
  const selectedPerson = memberById(selectedPersonId);
  const thread = useMemo(
    () =>
      selectedPersonId !== null && familyIds.has(selectedPersonId)
        ? messages.filter((m) => m.person_id === selectedPersonId)
        : [],
    [messages, selectedPersonId, familyIds],
  );

  function toAppError(err: unknown): AppError {
    const detail = err instanceof Error ? err.message : undefined;
    const code = err instanceof ApiError ? err.code : undefined;
    if (detail) console.error("[Parivaar]", code ?? "error", detail);
    if (code === "missing_api_key" || (detail && /SARVAM_API_KEY|api key/i.test(detail))) {
      return { kind: "setup", detail };
    }
    return { kind: "generic", detail };
  }

  useEffect(() => {
    writeStorage(STORAGE_KEYS.lang, uiLang);
  }, [uiLang]);

  useEffect(() => {
    writeStorage(STORAGE_KEYS.homeDraft, composer);
  }, [composer]);

  useEffect(() => {
    function onHashChange() {
      const next = parseHashRoute();
      setView(next.view);
      setNotFound(next.notFound);
    }
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  function goToView(id: SectionId) {
    setView(id);
    setNotFound(false);
    writeStorage(STORAGE_KEYS.view, id);
    if (typeof window !== "undefined") {
      const targetHash = `#/${id}`;
      if (window.location.hash !== targetHash) {
        window.location.hash = targetHash;
      }
      window.scrollTo({ top: 0 });
    }
  }

  function openThread(personId: number) {
    setSelectedPersonId(personId);
    goToView("messages");
  }

  function fillComposer(text: string) {
    setComposer(text);
    goToView("home");
    composerRef.current?.focus();
  }

  /* ------------------------------ voice flow ------------------------------ */

  async function processUtterance(
    text: string,
    langCode: string,
    sttMock: boolean,
  ) {
    const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
    setTranscript(text);
    setLanguage(langCode);
    setReplyText("");
    setIntentCreated(null);
    setIntentClarify(false);
    setAudioState("idle");
    setPhase("thinking");

    const intentRes = await parseIntent(text, langCode);
    const textArrivedAt = typeof performance !== "undefined" ? performance.now() : Date.now();
    const sendToTextMs = Math.round(textArrivedAt - t0);

    setReplyText(intentRes.reply_text);
    setIntentCreated(intentRes.created);
    setIntentClarify(intentRes.needs_clarification);
    setMock(sttMock || intentRes.mock);
    setPhase("done");
    setAudioState("preparing");

    // Start TTS immediately in parallel — never block voice playback on list refreshes.
    const ttsPromise = speakTextCached(intentRes.reply_text, langCode)
      .then(async ({ speech, cached }) => {
        setMock(sttMock || intentRes.mock || speech.mock);
        const started = await playBase64Audio(speech.audio_base64, speech.audio_format);
        const audioStartAt = typeof performance !== "undefined" ? performance.now() : Date.now();
        const textToAudioMs = Math.round(audioStartAt - textArrivedAt);
        console.debug("[Parivaar voice]", { sendToTextMs, textToAudioMs, cached, autoplay: started });
        setAudioState(started ? "playing" : "ready");
      })
      .catch(() => {
        setAudioState("error");
      });

    if (intentRes.created?.type === "reminder") {
      void fetchReminders()
        .then((latest) => setReminders(latest))
        .catch(() => {});
    } else if (intentRes.created?.type === "message") {
      void fetchMessages()
        .then((latest) => setMessages(latest))
        .catch(() => {});
      // Refresh once more shortly after so background Mayura English translation appears.
      window.setTimeout(() => {
        void fetchMessages()
          .then((latest) => setMessages(latest))
          .catch(() => {});
      }, 1500);
    }

    await ttsPromise;
  }

  async function handleRecording(blob: Blob) {
    setPhase("thinking");
    try {
      const result = await transcribeAudio(blob);
      setComposer(result.transcript);
      await processUtterance(
        result.transcript,
        result.language_code,
        result.mock,
      );
    } catch (err) {
      setError(toAppError(err));
      setPhase("error");
    }
  }

  async function toggleRecording() {
    if (phase === "recording") {
      recorderRef.current?.stop();
      return;
    }
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        const mimeType =
          (recorder.mimeType || "audio/webm").split(";")[0].trim() || "audio/webm";
        void handleRecording(new Blob(chunksRef.current, { type: mimeType }));
      };
      recorderRef.current = recorder;
      recorder.start();
      setPhase("recording");
    } catch (err) {
      const name = (err as { name?: string } | null)?.name ?? "";
      const denied = name === "NotAllowedError" || name === "PermissionDeniedError";
      setError({ kind: denied ? "mic_denied" : "mic" });
      setPhase("error");
    }
  }

  async function sendComposer() {
    const text = composer.trim();
    if (!text || busy) return;
    setError(null);
    setComposer("");
    try {
      await processUtterance(text, LANG_CODE[uiLang], false);
    } catch (err) {
      setComposer(text);
      setError(toAppError(err));
      setPhase("error");
    }
  }

  async function replay() {
    const spoken = replyText || transcript;
    if (!spoken) return;
    setAudioState("preparing");
    try {
      const { speech } = await speakTextCached(spoken, language);
      const started = await playBase64Audio(speech.audio_base64, speech.audio_format);
      setAudioState(started ? "playing" : "ready");
    } catch (err) {
      setAudioState("error");
      setError(toAppError(err));
      setPhase("error");
    }
  }

  /* ------------------------------- CRUD actions ------------------------------- */

  async function handleMarkTalked(member: FamilyMember) {
    try {
      const updated = await markTalked(member.id);
      setFamily((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
    } catch (err) {
      setError(toAppError(err));
      setPhase("error");
    }
  }

  const errorTitle =
    error?.kind === "setup"
      ? t.setupTitle
      : error?.kind === "mic_denied"
        ? t.micDenied
        : error?.kind === "mic"
          ? t.micError
          : t.errorTitle;
  const errorSub =
    error?.kind === "setup" ? t.setupSub : error?.kind === "generic" ? t.errorSub : null;

  const todayLabel = new Intl.DateTimeFormat(LOCALE[uiLang], {
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(new Date());

  const langSwitcher = (
    <div role="group" aria-label="Language / भाषा" className="glass flex shrink-0 rounded-full p-1">
      {LANG_OPTIONS.map((opt) => {
        const active = uiLang === opt.id;
        return (
          <button
            key={opt.id}
            type="button"
            aria-pressed={active}
            onClick={() => setUiLang(opt.id)}
            className={`min-h-11 whitespace-nowrap rounded-full px-3 text-sm font-semibold transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow sm:px-4 sm:text-base ${
              active ? "bg-white text-night shadow" : "text-white/75 hover:bg-white/10 hover:text-white"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );

  const brand = (
    <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
      <LogoMark className="h-10 w-10 shrink-0 drop-shadow-lg sm:h-11 sm:w-11" />
      <div className="min-w-0 leading-tight">
        <p className="whitespace-nowrap text-[1.2rem] font-extrabold tracking-tight text-white sm:text-[1.3rem]">
          परिवार <span className="hidden font-bold text-amber-glow sm:inline">Parivaar</span>
        </p>
        <p className="hidden truncate text-sm text-ink-muted sm:block">{t.brandSub}</p>
      </div>
    </div>
  );

  const avatar = (member: FamilyMember, size = "h-12 w-12 text-lg") => {
    const label = getAvatarLabel(member, family, uiLang);
    const isMulti = graphemes(label).length > 1;
    return (
      <span
        aria-hidden
        className={`flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br font-extrabold text-white shadow-md ring-2 ring-white/20 ${size} ${isMulti ? "!text-[0.95rem] tracking-tight" : ""} ${AVATAR_GRADIENTS[Math.abs(member.id) % AVATAR_GRADIENTS.length]}`}
      >
        {label}
      </span>
    );
  };

  const youMember = family.find((m) => m.relation === "You");

  return (
    <div translate="no" className="notranslate relative min-h-screen">
      <div aria-hidden className="stage-bg fixed inset-0" />

      <div className="relative flex">
        {/* ---------- Sidebar (desktop) ---------- */}
        <aside className="sticky top-0 hidden h-screen w-80 shrink-0 flex-col border-r border-line bg-white/[0.02] px-5 py-6 backdrop-blur-xl lg:flex">
          {brand}

          <nav aria-label="Parivaar" className="mt-8 flex flex-col gap-1.5">
            {NAV_IDS.map((id) => {
              const Icon = NAV_ICONS[id];
              const active = view === id;
              return (
                <button
                  key={id}
                  type="button"
                  aria-current={active ? "page" : undefined}
                  onClick={() => goToView(id)}
                  className={`relative flex min-h-12 items-center gap-3 rounded-2xl px-4 text-lg font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow ${
                    active
                      ? "border border-white/12 bg-white/10 text-white shadow-sm"
                      : "border border-transparent text-white/70 hover:bg-white/[0.06] hover:text-white"
                  }`}
                >
                  {active && (
                    <span
                      aria-hidden
                      className="h-5 w-1 rounded-full bg-gradient-to-b from-amber-glow to-saffron"
                    />
                  )}
                  <Icon className={`h-5 w-5 shrink-0 ${active ? "text-amber-glow" : ""}`} />
                  {t.nav[id]}
                </button>
              );
            })}
          </nav>

          {/* Family person cards (mini family tree) */}
          <div className="mt-8 min-h-0 flex-1 overflow-y-auto pr-0.5">
            <p className={`px-1 text-ink-muted ${eyebrowCls(uiLang)}`}>
              {t.familyCircle}
            </p>
            {loading ? (
              <SidebarSkeleton label={t.loading} />
            ) : (
              <ul className="mt-3 flex flex-col gap-2">
                {family.map((member) => {
                  const isThreadActive = view === "messages" && selectedPersonId === member.id;
                  return (
                    <li key={member.id}>
                      <button
                        type="button"
                        aria-current={isThreadActive ? "true" : undefined}
                        onClick={() => openThread(member.id)}
                        className={`glass flex w-full items-center gap-3 rounded-2xl px-3.5 py-3 text-left transition active:scale-[0.99] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow ${
                          isThreadActive
                            ? "border-amber-glow/40 bg-white/[0.11] shadow-sm"
                            : "hover:bg-white/[0.09]"
                        }`}
                      >
                        {avatar(member)}
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-lg font-bold leading-tight text-white">
                            {displayName(member, uiLang)}
                          </span>
                          <span className="block truncate text-sm leading-snug text-ink-muted">
                            {displayRelation(member, uiLang)} ·{" "}
                            {lastTalkedLabel(member.last_talked_at, uiLang)}
                          </span>
                        </span>
                        <MessageIcon
                          className={`h-5 w-5 shrink-0 ${isThreadActive ? "text-amber-glow" : "text-white/50"}`}
                        />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {/* User chip */}
          {youMember && (
            <div className="glass mt-5 flex items-center gap-3 rounded-full py-2 pl-2 pr-5">
              {avatar(youMember, "h-11 w-11 text-base")}
              <span className="min-w-0 leading-tight">
                <span className="block truncate text-base font-bold text-white">
                  {displayName(youMember, uiLang)}
                </span>
                <span className="block text-sm text-ink-muted">{t.you}</span>
              </span>
            </div>
          )}
        </aside>

        {/* ---------- Main column ---------- */}
        <div className="min-w-0 flex-1">
          {/* Top bar: date instead of the duplicated subtitle */}
          <header className="sticky top-0 z-20 border-b border-line bg-night/70 backdrop-blur-xl">
            <div className="mx-auto flex w-full max-w-5xl items-center justify-between gap-2 px-4 py-2.5 sm:px-6 sm:py-3">
              <div className="min-w-0 lg:hidden">{brand}</div>
              <p className="hidden items-center gap-2.5 text-base font-semibold capitalize text-ink-soft lg:flex">
                <span aria-hidden className="h-2 w-2 rounded-full bg-pine shadow-[0_0_8px_rgba(52,211,171,0.75)]" />
                {todayLabel}
              </p>
              <div className="shrink-0 lg:ml-auto">{langSwitcher}</div>
            </div>
          </header>

          <main className="mx-auto w-full max-w-5xl px-4 pb-44 pt-8 sm:px-6 sm:pt-10 lg:pb-24 lg:pt-12">
            {loadError && (
              <div role="alert" className="glass mx-auto mb-8 flex max-w-3xl flex-wrap items-center gap-4 rounded-3xl p-5 shadow-card">
                <AlertIcon className="h-7 w-7 shrink-0 text-amber-glow" />
                <p className="min-w-0 flex-1 text-lg text-white/85">{t.loadError}</p>
                <button
                  type="button"
                  onClick={() => void loadAll()}
                  className="min-h-12 rounded-full bg-white px-6 text-lg font-bold text-night transition hover:bg-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                >
                  {t.retry}
                </button>
              </div>
            )}

            {notFound ? (
              <section
                aria-label={t.notFoundTitle}
                className="glass mx-auto max-w-xl rounded-3xl p-8 text-center shadow-card"
              >
                <AlertIcon className="mx-auto h-10 w-10 text-amber-glow" />
                <h1 className="mt-4 text-3xl font-extrabold text-white">{t.notFoundTitle}</h1>
                <p className="mt-2 text-lg text-ink-soft">{t.notFoundSub}</p>
                <button
                  type="button"
                  onClick={() => goToView("home")}
                  className="mt-6 min-h-12 rounded-full bg-white px-7 text-lg font-bold text-night transition hover:bg-amber-glow active:scale-95"
                >
                  {t.goHome}
                </button>
              </section>
            ) : (
              <>
            {view === "home" && (
              <HomeView
                t={t}
                uiLang={uiLang}
                phase={phase}
                recording={recording}
                busy={busy}
                statusText={statusText}
                composer={composer}
                setComposer={setComposer}
                composerRef={composerRef}
                toggleRecording={toggleRecording}
                sendComposer={sendComposer}
                fillComposer={fillComposer}
                transcript={transcript}
                replyText={replyText}
                intentCreated={intentCreated}
                intentClarify={intentClarify}
                mock={mock}
                audioState={audioState}
                replay={replay}
                error={error}
                errorTitle={errorTitle}
                errorSub={errorSub}
                clearError={() => setPhase("idle")}
                family={family}
                loading={loading}
                loadError={loadError}
                onRetry={loadAll}
                insightMember={insightMember}
                insightDays={insightDays}
                insightNeedsCall={insightNeedsCall}
                onMarkTalked={handleMarkTalked}
                upcomingReminders={upcomingReminders}
                latestMessages={latestMessages}
                memberById={memberById}
                goToView={goToView}
                openThread={openThread}
                avatar={avatar}
              />
            )}
            {view === "reminders" && (
              <RemindersView
                t={t}
                uiLang={uiLang}
                reminders={reminders}
                setReminders={setReminders}
                family={family}
                memberById={memberById}
                loading={loading}
                onError={(err) => {
                  setError(toAppError(err));
                  setPhase("error");
                  goToView("home");
                }}
              />
            )}
            {view === "messages" && (
              <MessagesView
                t={t}
                uiLang={uiLang}
                family={family}
                selectedPerson={selectedPerson}
                setSelectedPersonId={setSelectedPersonId}
                thread={thread}
                setMessages={setMessages}
                loading={loading}
                avatar={avatar}
                onError={(err) => {
                  setError(toAppError(err));
                  setPhase("error");
                }}
                error={error}
                errorTitle={errorTitle}
                errorSub={errorSub}
                clearError={() => setPhase("idle")}
              />
            )}
            {view === "family" && (
              <FamilyView
                t={t}
                uiLang={uiLang}
                family={family}
                setFamily={setFamily}
                loading={loading}
                avatar={avatar}
                onMarkTalked={handleMarkTalked}
                onMemberDeleted={(deletedId) => {
                  setReminders((prev) => prev.filter((r) => r.person_id !== deletedId));
                  setMessages((prev) => prev.filter((m) => m.person_id !== deletedId));
                  setSelectedPersonId((prev) => (prev === deletedId ? null : prev));
                }}
                openThread={openThread}
                onError={(err) => {
                  setError(toAppError(err));
                  setPhase("error");
                  goToView("home");
                }}
              />
            )}
              </>
            )}

            <footer className="mt-12 border-t border-line pt-6">
              <p className="text-center text-sm font-medium text-ink-muted">{t.footer}</p>
            </footer>
          </main>
        </div>
      </div>

      {/* ---------- Mobile bottom nav with floating orb mic ---------- */}
      <nav
        aria-label="Parivaar"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-night/85 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl lg:hidden"
      >
        <div className="relative mx-auto grid max-w-lg grid-cols-5 items-end px-1.5 sm:px-2">
          {(["home", "reminders"] as SectionId[]).map((id) => {
            const Icon = NAV_ICONS[id];
            const active = view === id;
            return (
              <button
                key={id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => goToView(id)}
                className={`flex min-h-16 flex-col items-center justify-center gap-1 rounded-2xl px-1 text-[0.78rem] font-semibold whitespace-nowrap transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow sm:text-sm ${
                  active ? "text-amber-glow" : "text-white/65 hover:text-white"
                }`}
              >
                <Icon className="h-6 w-6 shrink-0" />
                {t.nav[id]}
              </button>
            );
          })}

          {/* Center floating orb mic */}
          <div className="relative flex justify-center">
            {recording && (
              <span
                aria-hidden
                className="orb-ring pointer-events-none absolute -top-7 h-16 w-16 rounded-full bg-rose-500/45"
              />
            )}
            <button
              type="button"
              onClick={() => {
                goToView("home");
                void toggleRecording();
              }}
              disabled={busy}
              aria-label={recording ? t.listening : t.quickMic}
              aria-pressed={recording}
              className={`relative -mt-7 flex h-16 w-16 items-center justify-center overflow-hidden rounded-full text-white ring-4 ring-night transition active:scale-95 focus-visible:outline-none focus-visible:ring-amber-glow disabled:opacity-85 ${
                recording ? "orb-recording" : "orb-iridescent"
              }`}
            >
              <span aria-hidden className="absolute left-[14%] top-[6%] h-[36%] w-[52%] rounded-full bg-white/50 blur-sm" />
              <span className="relative flex h-9 w-9 items-center justify-center rounded-full bg-black/25">
                {busy ? <SpinnerIcon className="h-5 w-5" /> : <MicIcon className="h-6 w-6" />}
              </span>
            </button>
          </div>

          {(["messages", "family"] as SectionId[]).map((id) => {
            const Icon = NAV_ICONS[id];
            const active = view === id;
            return (
              <button
                key={id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => goToView(id)}
                className={`flex min-h-16 flex-col items-center justify-center gap-1 rounded-2xl px-1 text-[0.78rem] font-semibold whitespace-nowrap transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow sm:text-sm ${
                  active ? "text-amber-glow" : "text-white/65 hover:text-white"
                }`}
              >
                <Icon className="h-6 w-6 shrink-0" />
                {t.nav[id]}
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}

type T = (typeof STRINGS)[UiLang];

/* ------------------------------- shared bits ------------------------------- */

function EditIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
    </svg>
  );
}
function TrashIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2m3 0-1 13a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1L6 7" />
      <path d="M10 11v6M14 11v6" />
    </svg>
  );
}
function PlusIcon({ className = "h-5 w-5" }: IconProps) {
  return (
    <svg {...base} className={className}>
      <path d="M12 5v14M5 12h14" strokeWidth={2.2} />
    </svg>
  );
}

const inputCls =
  "min-h-14 w-full rounded-2xl border border-line-strong bg-white/[0.06] px-4 text-lg text-white placeholder:text-white/50 transition focus:border-amber-glow/60 focus:outline-none focus:ring-2 focus:ring-amber-glow/40 [color-scheme:dark]";
const selectCls = `${inputCls} parivaar-select cursor-pointer`;
const labelCls = "mb-2 block text-base font-bold text-ink-soft";
const primaryBtn =
  "inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-gradient-to-r from-saffron to-rose-500 px-7 text-lg font-bold text-white shadow-lg shadow-saffron/30 transition hover:brightness-110 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow";

function SidebarSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-label={label} className="mt-3 flex flex-col gap-2">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="glass flex items-center gap-3 rounded-2xl px-3.5 py-3">
          <span className="skeleton h-12 w-12 shrink-0 rounded-full" />
          <span className="flex-1 space-y-2">
            <span className="skeleton block h-4 w-24 rounded-full" />
            <span className="skeleton block h-3 w-32 rounded-full" />
          </span>
        </div>
      ))}
    </div>
  );
}

function CardSkeleton({ label, rows = 3 }: { label: string; rows?: number }) {
  return (
    <div role="status" aria-label={label} className="mt-4 space-y-3 py-2">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="space-y-2 py-2">
          <div className="skeleton h-5 w-3/4 rounded-full" />
          <div className="skeleton h-4 w-1/2 rounded-full" />
        </div>
      ))}
    </div>
  );
}

function GridSkeleton({ label, count = 4 }: { label: string; count?: number }) {
  return (
    <div role="status" aria-label={label} className="mt-4 grid gap-3 sm:grid-cols-2">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="glass flex items-center gap-4 rounded-3xl p-6">
          <span className="skeleton h-16 w-16 shrink-0 rounded-full" />
          <span className="flex-1 space-y-2.5">
            <span className="skeleton block h-5 w-28 rounded-full" />
            <span className="skeleton block h-4 w-36 rounded-full" />
          </span>
        </div>
      ))}
    </div>
  );
}

function ErrorCard({
  error,
  errorTitle,
  errorSub,
  retryLabel,
  clearError,
}: {
  error: AppError | null;
  errorTitle: string;
  errorSub: string | null;
  retryLabel: string;
  clearError: () => void;
}) {
  if (!error) return null;
  return (
    <div
      role="alert"
      className="rise-in glass mx-auto mt-8 flex max-w-3xl items-start gap-4 rounded-3xl border-amber-glow/25 p-6 shadow-card"
    >
      <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-amber-glow/15 text-amber-glow">
        <AlertIcon />
      </span>
      <div>
        <p className="text-2xl font-bold leading-snug text-white">{errorTitle}</p>
        {errorSub && <p className="mt-1.5 text-lg leading-relaxed text-ink-soft">{errorSub}</p>}
        <button
          type="button"
          onClick={clearError}
          className="mt-4 min-h-12 rounded-full bg-white px-6 text-lg font-bold text-night shadow transition hover:bg-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
        >
          {retryLabel}
        </button>
      </div>
    </div>
  );
}

function EmptyState({
  icon,
  title,
  sub,
  tone,
}: {
  icon: React.ReactNode;
  title: string;
  sub: string;
  tone: "amber" | "pine";
}) {
  return (
    <div
      className={`mt-4 rounded-3xl border border-dashed px-5 py-6 text-center ${
        tone === "amber"
          ? "border-amber-glow/30 bg-amber-glow/[0.06]"
          : "border-pine/35 bg-pine/[0.07]"
      }`}
    >
      <span
        className={`mx-auto flex h-14 w-14 items-center justify-center rounded-full text-white shadow-lg ${
          tone === "amber"
            ? "bg-gradient-to-br from-amber-glow to-saffron shadow-saffron/30"
            : "bg-gradient-to-br from-pine-deep to-pine shadow-pine/25"
        }`}
      >
        {icon}
      </span>
      <p className="mt-3 text-xl font-bold text-white">{title}</p>
      <p className="mx-auto mt-1 max-w-sm text-base leading-relaxed text-ink-muted">{sub}</p>
    </div>
  );
}

/* --------------------------------- Home --------------------------------- */

interface HomeProps {
  t: T;
  uiLang: UiLang;
  phase: Phase;
  recording: boolean;
  busy: boolean;
  statusText: string;
  composer: string;
  setComposer: (v: string) => void;
  composerRef: React.RefObject<HTMLInputElement | null>;
  toggleRecording: () => Promise<void>;
  sendComposer: () => Promise<void>;
  fillComposer: (text: string) => void;
  transcript: string;
  replyText: string;
  intentCreated: { type: "reminder" | "message"; id: number } | null;
  intentClarify: boolean;
  mock: boolean;
  audioState: "idle" | "preparing" | "playing" | "ready" | "error";
  replay: () => Promise<void>;
  error: AppError | null;
  errorTitle: string;
  errorSub: string | null;
  clearError: () => void;
  family: FamilyMember[];
  loading: boolean;
  loadError: boolean;
  onRetry: () => Promise<void>;
  insightMember: FamilyMember | null;
  insightDays: number | null;
  insightNeedsCall: boolean;
  onMarkTalked: (m: FamilyMember) => Promise<void>;
  upcomingReminders: Reminder[];
  latestMessages: FamilyMessage[];
  memberById: (id: number | null) => FamilyMember | null;
  goToView: (id: SectionId) => void;
  openThread: (personId: number) => void;
  avatar: (m: FamilyMember, size?: string) => React.ReactNode;
}

function HomeView(p: HomeProps) {
  const { t, uiLang } = p;
  return (
    <>
      {/* ----- Center stage ----- */}
      <section className="flex scroll-mt-24 flex-col items-center text-center">
        <div className="rise-in relative">
          <span
            aria-hidden
            className="orb-breathe absolute -inset-10 rounded-full bg-[radial-gradient(circle,rgba(245,166,35,0.4),transparent_65%)] blur-2xl"
          />
          {p.recording && (
            <>
              <span aria-hidden className="orb-ring absolute inset-0 rounded-full bg-rose-500/40" />
              <span aria-hidden className="orb-ring orb-ring-delayed absolute inset-0 rounded-full bg-amber-glow/35" />
            </>
          )}
          <button
            type="button"
            onClick={() => void p.toggleRecording()}
            disabled={p.busy}
            aria-label={p.statusText}
            aria-pressed={p.recording}
            className={`orb-float relative flex h-40 w-40 items-center justify-center overflow-hidden rounded-full text-white transition-transform duration-200 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-amber-glow/70 focus-visible:ring-offset-4 focus-visible:ring-offset-night disabled:cursor-wait disabled:opacity-85 sm:h-44 sm:w-44 ${
              p.recording ? "orb-recording" : "orb-iridescent hover:scale-[1.04] active:scale-95"
            }`}
          >
            <span
              aria-hidden
              className="orb-sheen pointer-events-none absolute -inset-4 bg-[conic-gradient(from_0deg,rgba(255,255,255,0.22),transparent_28%,rgba(52,211,171,0.18)_52%,transparent_76%,rgba(255,255,255,0.22))]"
            />
            <span aria-hidden className="absolute left-[14%] top-[6%] h-[36%] w-[52%] rounded-full bg-white/50 blur-md" />
            <span className="relative flex h-20 w-20 items-center justify-center rounded-full bg-black/25 shadow-inner ring-1 ring-white/15 backdrop-blur-sm">
              {p.busy ? (
                <SpinnerIcon className="h-10 w-10" />
              ) : p.recording ? (
                <Waveform />
              ) : (
                <MicIcon className="h-11 w-11 drop-shadow" />
              )}
            </span>
          </button>
        </div>

        <h1
          className="rise-in mt-7 text-4xl font-extrabold leading-[1.24] tracking-tight text-white sm:text-5xl lg:text-6xl"
          style={{ animationDelay: "0.14s" }}
        >
          {t.greeting}
          <span className="mt-1 block bg-gradient-to-r from-amber-glow via-saffron to-rose-400 bg-clip-text pb-1 text-transparent">
            {t.helpLine}
          </span>
        </h1>
        <p
          className="rise-in mt-3 max-w-xl text-balance text-lg leading-relaxed text-ink-soft sm:text-xl"
          style={{ animationDelay: "0.2s" }}
        >
          {t.greetingSub}
        </p>

        {/* Status pill sits under the greeting, not floating above it */}
        <div className="rise-in mt-4 flex flex-wrap items-center justify-center gap-2.5" style={{ animationDelay: "0.23s" }}>
          <p
            aria-live="polite"
            className="glass inline-flex min-h-11 items-center gap-2.5 rounded-full px-5 text-base font-bold text-amber-glow sm:text-lg"
          >
            <span
              aria-hidden
              className={`h-2.5 w-2.5 rounded-full ${p.recording ? "animate-pulse bg-rose-400" : "bg-pine"}`}
            />
            {p.statusText}
          </p>
          {p.recording && (
            <button
              type="button"
              onClick={() => void p.toggleRecording()}
              className="inline-flex min-h-11 items-center gap-2 rounded-full bg-rose-500 px-5 text-base font-bold text-white shadow-lg shadow-rose-500/30 transition hover:bg-rose-400 active:scale-95"
            >
              {t.stopRecording}
            </button>
          )}
        </div>

        {/* Show mic / error banner immediately right under the orb where user clicked */}
        {p.phase === "error" && (
          <div className="w-full max-w-3xl">
            <ErrorCard
              error={p.error}
              errorTitle={p.errorTitle}
              errorSub={p.errorSub}
              retryLabel={t.retry}
              clearError={p.clearError}
            />
          </div>
        )}

        {/* Composer */}
        <form
          className="rise-in glass-strong mt-5 flex w-full max-w-3xl items-center gap-2 rounded-[2rem] p-2 shadow-card transition focus-within:border-amber-glow/50 focus-within:ring-2 focus-within:ring-amber-glow/40 sm:p-2.5"
          style={{ animationDelay: "0.26s" }}
          onSubmit={(e) => {
            e.preventDefault();
            void p.sendComposer();
          }}
        >
          <input
            ref={p.composerRef}
            type="text"
            value={p.composer}
            onChange={(e) => p.setComposer(e.target.value)}
            placeholder={t.composerPlaceholder}
            aria-label={t.composerPlaceholder}
            className="min-h-14 min-w-0 flex-1 bg-transparent px-4 text-xl text-white placeholder:text-white/50 focus:outline-none"
          />
          <button
            type="button"
            onClick={() => void p.toggleRecording()}
            disabled={p.busy}
            aria-label={t.composerMic}
            aria-pressed={p.recording}
            className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-full transition active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow ${
              p.recording ? "bg-rose-500 text-white" : "bg-white/[0.09] text-white hover:bg-white/[0.16]"
            }`}
          >
            <MicIcon className="h-7 w-7" />
          </button>
          <button
            type="submit"
            disabled={p.busy || !p.composer.trim()}
            aria-label={t.send}
            className="flex h-14 shrink-0 items-center gap-2 rounded-full bg-white px-5 text-lg font-bold text-night shadow transition hover:bg-amber-glow active:scale-95 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
          >
            <SendIcon className="h-5 w-5" />
            <span className="hidden sm:inline">{t.send}</span>
          </button>
        </form>

        <div className="rise-in mt-5" style={{ animationDelay: "0.32s" }}>
          <p className={`text-ink-muted ${eyebrowCls(uiLang)}`}>{t.trySaying}</p>
          <ul className="mt-3 flex flex-wrap justify-center gap-2.5">
            {t.chips.map((chip) => (
              <li key={chip}>
                <button
                  type="button"
                  onClick={() => p.fillComposer(chip)}
                  className="glass min-h-11 rounded-full px-4 py-2 text-base font-medium text-white/85 transition hover:border-white/20 hover:bg-white/[0.12] hover:text-white active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                >
                  “{chip}”
                </button>
              </li>
            ))}
          </ul>
        </div>
      </section>

      {/* Conversation */}
      {p.transcript && p.phase !== "error" && (
        <section aria-label={t.youSaid} className="rise-in glass mx-auto mt-10 max-w-3xl rounded-3xl p-6 shadow-card sm:p-7">
          <div className="flex justify-end">
            <div className="max-w-[88%] rounded-3xl rounded-br-lg bg-gradient-to-br from-saffron to-rose-500 px-5 py-4 text-white shadow-lg">
              <p className={`text-white/85 ${eyebrowCls(uiLang)}`}>{t.youSaid}</p>
              <p className="mt-1 break-words text-2xl font-semibold leading-snug [overflow-wrap:anywhere]">{p.transcript}</p>
            </div>
          </div>
          <div className="mt-4 flex items-end gap-3">
            <LogoMark className="h-10 w-10 shrink-0" />
            <div className="glass-strong max-w-[88%] rounded-3xl rounded-bl-lg px-5 py-4">
              <p className={`text-amber-glow ${eyebrowCls(uiLang)}`}>{t.replyLabel}</p>
              {p.busy && !p.replyText ? (
                <div role="status" aria-label={t.thinking} className="mt-2 flex items-center gap-2 text-lg text-ink-soft">
                  <SpinnerIcon className="h-5 w-5 text-amber-glow" />
                  <span>{t.thinking}</span>
                </div>
              ) : (
                <>
                  {p.intentCreated && (
                    <p
                      className={`mt-2 inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-sm font-bold ${
                        p.intentCreated.type === "reminder"
                          ? "bg-amber-glow/15 text-amber-glow"
                          : "bg-pine/20 text-pine"
                      }`}
                    >
                      <CheckIcon className="h-4 w-4" />
                      {p.intentCreated.type === "reminder"
                        ? t.reminderSavedBadge
                        : t.messageSavedBadge}
                    </p>
                  )}
                  {!p.intentCreated && p.intentClarify && (
                    <p className="mt-2 inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-sm font-semibold text-ink-soft">
                      <SparkIcon className="h-4 w-4 text-amber-glow" />
                      {t.clarifyBadge}
                    </p>
                  )}
                  <p className="mt-1.5 break-words text-xl leading-snug text-white [overflow-wrap:anywhere]">
                    {p.replyText || t.replyText}
                  </p>
                  <button
                    type="button"
                    onClick={() => void p.replay()}
                    className="mt-3 inline-flex min-h-12 items-center gap-2 rounded-full bg-white px-5 text-lg font-bold text-night transition hover:bg-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                  >
                    {p.audioState === "preparing" ? (
                      <>
                        <SpinnerIcon className="h-5 w-5" />
                        {t.audioPreparing}
                      </>
                    ) : p.audioState === "playing" ? (
                      <>
                        <PlayIcon />
                        {t.audioPlaying}
                      </>
                    ) : (
                      <>
                        <PlayIcon />
                        {t.listenReply}
                      </>
                    )}
                  </button>
                </>
              )}
            </div>
          </div>
          {p.mock && (
            <p className="mt-5 inline-flex items-center gap-2 rounded-full bg-white/[0.07] px-3.5 py-1.5 text-sm font-semibold text-amber-glow">
              <span aria-hidden className="h-2 w-2 rounded-full bg-amber-glow" />
              {t.mockBadge}
            </p>
          )}
        </section>
      )}

      {/* ----- AI Insight nudge (or warm empty-family card) ----- */}
      {!p.loading && !p.loadError && !p.insightMember && (
        <section
          aria-label={t.familyEmptyTitle}
          className="rise-in glass mx-auto mt-10 max-w-3xl rounded-3xl p-7 text-center shadow-card"
        >
          <UsersIcon className="mx-auto h-8 w-8 text-amber-glow" />
          <p className="mt-3 text-2xl font-extrabold text-white">{t.familyEmptyTitle}</p>
          <p className="mx-auto mt-1.5 max-w-lg text-base text-ink-soft">{t.familyEmptySub}</p>
          <button
            type="button"
            onClick={() => p.goToView("family")}
            className="mt-5 inline-flex min-h-12 items-center gap-2 rounded-full bg-white px-6 text-base font-bold text-night transition hover:bg-amber-glow active:scale-95"
          >
            <PlusIcon className="h-5 w-5" />
            {t.addFamilyCta}
          </button>
        </section>
      )}
      {p.insightMember && (
        <section
          aria-label={t.insightLabel}
          className="rise-in relative mx-auto mt-10 max-w-3xl overflow-hidden rounded-3xl border border-amber-glow/25 bg-gradient-to-br from-amber-glow/[0.14] via-white/[0.05] to-transparent p-6 shadow-card backdrop-blur-xl sm:p-7"
          style={{ animationDelay: "0.38s" }}
        >
          <div aria-hidden className="absolute -right-16 -top-16 h-48 w-48 rounded-full bg-amber-glow/20 blur-3xl" />
          <p className={`relative flex items-center gap-2 text-amber-glow ${eyebrowCls(uiLang)}`}>
            <SparkIcon className="h-4 w-4" />
            {t.insightLabel}
          </p>
          <div className="relative mt-3 flex flex-wrap items-center gap-5">
            {p.avatar(p.insightMember, "h-[4.5rem] w-[4.5rem] text-3xl")}
            <div className="min-w-0 flex-1">
              <p className="text-2xl font-extrabold leading-snug tracking-tight text-white sm:text-3xl">
                {p.insightNeedsCall
                  ? insightTitle(displayName(p.insightMember, uiLang), p.insightDays, uiLang)
                  : t.insightAllGood}
              </p>
              <p className="mt-1 text-lg text-ink-soft">
                {p.insightNeedsCall ? t.insightSub : t.insightAllGoodSub}
              </p>
            </div>
          </div>
          {p.insightNeedsCall ? (
            <button
              type="button"
              onClick={() => void p.onMarkTalked(p.insightMember!)}
              className="relative mt-5 flex min-h-14 w-full items-center justify-center gap-2.5 rounded-full bg-gradient-to-r from-saffron to-rose-500 text-xl font-bold text-white shadow-lg shadow-saffron/30 transition hover:brightness-110 active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
            >
              <PhoneIcon />
              {t.callToday}
            </button>
          ) : (
            <p className="relative mt-5 flex min-h-14 w-full items-center justify-center gap-2.5 rounded-full bg-pine/20 text-xl font-bold text-pine">
              <CheckIcon />
              {t.calledToday}
            </p>
          )}
          <p className="relative mt-3 text-center text-sm text-ink-muted">
            {t.lastCalled} · {displayName(p.insightMember, uiLang)} ·{" "}
            {lastSpokePhrase(p.insightMember.last_talked_at, uiLang)}
          </p>
        </section>
      )}

      {/* ----- Family person cards (mobile/tablet) ----- */}
      <section aria-label={t.familyCircle} className="mx-auto mt-10 max-w-3xl lg:hidden">
        <h2 className={`flex items-center gap-2 text-ink-muted ${eyebrowCls(uiLang)}`}>
          <UsersIcon className="h-4 w-4 text-amber-glow" />
          {t.familyCircle}
        </h2>
        {p.loading ? (
          <GridSkeleton label={t.loading} count={4} />
        ) : (
          <ul className="mt-4 grid grid-cols-2 gap-3">
            {p.family.map((member) => (
              <li key={member.id}>
                <button
                  type="button"
                  onClick={() => p.openThread(member.id)}
                  className="glass flex w-full flex-col items-center gap-2 rounded-3xl px-4 py-5 text-center transition hover:bg-white/[0.09] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                >
                  {p.avatar(member, "h-16 w-16 text-2xl")}
                  <span className="text-xl font-bold leading-tight text-white">
                    {displayName(member, uiLang)}
                  </span>
                  <span className="text-sm text-ink-muted">
                    {displayRelation(member, uiLang)} · {lastTalkedLabel(member.last_talked_at, uiLang)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* ----- Reminders + Messages cards (real data) ----- */}
      <div className="mx-auto mt-10 grid max-w-3xl min-w-0 gap-4 sm:grid-cols-2">
        <section aria-label={t.reminders} className="glass min-w-0 overflow-hidden rounded-3xl p-6 shadow-card transition duration-300 hover:-translate-y-0.5 hover:bg-white/[0.07]">
          <div className="flex items-center justify-between gap-3">
            <h2 className={`flex items-center gap-2 text-ink-muted ${eyebrowCls(uiLang)}`}>
              <BellIcon className="h-4 w-4 shrink-0 text-amber-glow" />
              {t.reminders}
            </h2>
            <button
              type="button"
              onClick={() => p.goToView("reminders")}
              className="min-h-11 shrink-0 rounded-full px-3 text-base font-bold text-amber-glow transition hover:bg-white/[0.08] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
            >
              {t.viewAll}
            </button>
          </div>
          {p.loading ? (
            <CardSkeleton label={t.loading} rows={2} />
          ) : p.loadError ? (
            <div className="mt-4 rounded-2xl border border-amber-glow/25 bg-amber-glow/[0.06] px-4 py-5 text-center">
              <p className="text-base font-medium text-ink-soft">{t.loadError}</p>
              <button
                type="button"
                onClick={() => void p.onRetry()}
                className="mt-3 min-h-11 rounded-full bg-white px-5 text-base font-bold text-night transition hover:bg-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
              >
                {t.retry}
              </button>
            </div>
          ) : p.upcomingReminders.length === 0 ? (
            <EmptyState icon={<BellIcon className="h-7 w-7" />} title={t.remindersEmpty} sub={t.remindersEmptySub} tone="amber" />
          ) : (
            <>
              <p className={`mt-3 text-ink-muted ${eyebrowCls(uiLang)}`}>{t.upcoming}</p>
              <ul className="mt-2 flex flex-col divide-y divide-line">
                {p.upcomingReminders.slice(0, 3).map((r) => {
                  const person = p.memberById(r.person_id);
                  return (
                    <li key={r.id} className="min-w-0 py-3">
                      <p className="truncate text-lg font-bold leading-snug text-white">{r.title}</p>
                      <p className="mt-0.5 truncate text-base text-ink-muted">
                        {formatDue(r.due_at, uiLang)}
                        {person ? ` · ${displayName(person, uiLang)}` : ` · ${t.everyone}`}
                      </p>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
        </section>

        <section aria-label={t.messages} className="glass min-w-0 overflow-hidden rounded-3xl p-6 shadow-card transition duration-300 hover:-translate-y-0.5 hover:bg-white/[0.07]">
          <div className="flex items-center justify-between gap-3">
            <h2 className={`flex items-center gap-2 text-ink-muted ${eyebrowCls(uiLang)}`}>
              <MessageIcon className="h-4 w-4 shrink-0 text-pine" />
              {t.messages}
            </h2>
            <button
              type="button"
              onClick={() => p.goToView("messages")}
              className="min-h-11 shrink-0 rounded-full px-3 text-base font-bold text-pine transition hover:bg-white/[0.08] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pine"
            >
              {t.viewAll}
            </button>
          </div>
          {p.loading ? (
            <CardSkeleton label={t.loading} rows={2} />
          ) : p.loadError ? (
            <div className="mt-4 rounded-2xl border border-pine/30 bg-pine/[0.06] px-4 py-5 text-center">
              <p className="text-base font-medium text-ink-soft">{t.loadError}</p>
              <button
                type="button"
                onClick={() => void p.onRetry()}
                className="mt-3 min-h-11 rounded-full bg-white px-5 text-base font-bold text-night transition hover:bg-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pine"
              >
                {t.retry}
              </button>
            </div>
          ) : p.latestMessages.length === 0 ? (
            <EmptyState icon={<MessageIcon className="h-7 w-7" />} title={t.messagesEmpty} sub={t.messagesEmptySub} tone="pine" />
          ) : (
            <>
              <p className={`mt-3 text-ink-muted ${eyebrowCls(uiLang)}`}>{t.latestMessages}</p>
              <ul className="mt-2 flex flex-col divide-y divide-line">
                {p.latestMessages.map((m) => {
                  const person = p.memberById(m.person_id);
                  return (
                    <li key={m.id} className="min-w-0">
                      <button
                        type="button"
                        onClick={() => p.openThread(m.person_id)}
                        className="-mx-2 w-[calc(100%+1rem)] min-w-0 rounded-xl px-2 py-3 text-left transition hover:bg-white/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pine"
                      >
                        <p className="truncate break-words text-lg font-bold leading-snug text-white [overflow-wrap:anywhere]">{m.body}</p>
                        <p className="mt-0.5 truncate text-base text-ink-muted">
                          {person ? displayName(person, uiLang) : ""} · {formatDue(m.created_at, uiLang)}
                        </p>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
        </section>
      </div>

      {/* ----- Feature strip ----- */}
      <section className="mx-auto mt-10 max-w-3xl">
        <ul className="grid gap-4 sm:grid-cols-3">
          {t.features.map((feature, i) => {
            const Icon = FEATURE_ICONS[i];
            const gradient = FEATURE_ICON_GRADIENTS[i];
            return (
              <li key={feature.title} className="glass rounded-3xl p-6 shadow-card transition duration-300 hover:-translate-y-1 hover:border-white/15 hover:bg-white/[0.08]">
                <span className={`flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br text-white shadow-lg ${gradient}`}>
                  <Icon className="h-6 w-6" />
                </span>
                <p className="mt-4 text-xl font-extrabold tracking-tight text-white">{feature.title}</p>
                <p className="mt-1.5 text-base leading-relaxed text-ink-muted">{feature.sub}</p>
              </li>
            );
          })}
        </ul>
      </section>
    </>
  );
}

/* ------------------------------- Reminders ------------------------------- */

function RemindersView({
  t,
  uiLang,
  reminders,
  setReminders,
  family,
  memberById,
  loading,
  onError,
}: {
  t: T;
  uiLang: UiLang;
  reminders: Reminder[];
  setReminders: React.Dispatch<React.SetStateAction<Reminder[]>>;
  family: FamilyMember[];
  memberById: (id: number | null) => FamilyMember | null;
  loading: boolean;
  onError: (err: unknown) => void;
}) {
  const [title, setTitle] = useState("");
  const [personId, setPersonId] = useState<string>("");
  const [due, setDue] = useState(defaultDueValue());
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editPersonId, setEditPersonId] = useState<string>("");
  const [editDue, setEditDue] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [search, setSearch] = useState("");

  const q = search.trim().toLowerCase();
  const matchesFilter = (r: Reminder) => {
    if (!q) return true;
    const person = memberById(r.person_id);
    const pName = person ? `${person.name} ${displayName(person, uiLang)}`.toLowerCase() : "";
    return r.title.toLowerCase().includes(q) || pName.includes(q);
  };

  const nowMs = Date.now();
  const upcomingList = reminders
    .filter((r) => !r.done && +new Date(r.due_at) >= nowMs && matchesFilter(r))
    .sort((a, b) => +new Date(a.due_at) - +new Date(b.due_at));
  const pastOrDoneList = reminders
    .filter((r) => (r.done || +new Date(r.due_at) < nowMs) && matchesFilter(r))
    .sort((a, b) => Number(a.done) - Number(b.done) || +new Date(b.due_at) - +new Date(a.due_at));

  function startEdit(r: Reminder) {
    setEditingId(r.id);
    setEditTitle(r.title);
    setEditPersonId(r.person_id !== null ? String(r.person_id) : "");
    setEditDue(toDatetimeLocalValue(r.due_at));
    setEditError(null);
    setConfirmDeleteId(null);
  }

  async function saveEdit(e: React.FormEvent, r: Reminder) {
    e.preventDefault();
    const clean = editTitle.trim();
    if (!clean || !editDue) return;
    const dueDate = new Date(editDue);
    if (Number.isNaN(dueDate.getTime()) || dueDate.getTime() <= Date.now()) {
      setEditError(t.pastTimeWarn);
      return;
    }
    setSaving(true);
    setEditError(null);
    try {
      const updated = await updateReminder(r.id, {
        title: clean,
        person_id: editPersonId ? Number(editPersonId) : null,
        due_at: dueDate.toISOString(),
      });
      setReminders((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
      setEditingId(null);
    } catch (err) {
      setEditError(err instanceof Error ? err.message : t.errorTitle);
    } finally {
      setSaving(false);
    }
  }

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim() || !due || saving) return;
    const dueDate = new Date(due);
    if (Number.isNaN(dueDate.getTime()) || dueDate.getTime() <= Date.now()) {
      setFormError(t.pastTimeWarn);
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const created = await createReminder({
        title: title.trim(),
        person_id: personId ? Number(personId) : null,
        due_at: dueDate.toISOString(),
      });
      setReminders((prev) => [...prev, created]);
      setTitle("");
      setDue(defaultDueValue());
    } catch (err) {
      setFormError(err instanceof Error ? err.message : t.errorTitle);
    } finally {
      setSaving(false);
    }
  }

  async function toggle(r: Reminder) {
    try {
      const updated = await patchReminder(r.id, !r.done);
      setReminders((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
    } catch (err) {
      onError(err);
    }
  }

  async function remove(r: Reminder) {
    try {
      await deleteReminder(r.id);
      setReminders((prev) => prev.filter((x) => x.id !== r.id));
      setConfirmDeleteId(null);
    } catch (err) {
      onError(err);
    }
  }

  return (
    <section aria-label={t.reminders} className="rise-in mx-auto max-w-3xl">
      <h1 className="flex items-center gap-3 text-4xl font-extrabold tracking-tight text-white sm:text-5xl">
        <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-amber-glow to-saffron text-white shadow-lg shadow-saffron/35">
          <BellIcon className="h-7 w-7" />
        </span>
        {t.reminders}
      </h1>

      <form onSubmit={add} className="glass mt-8 rounded-3xl p-6 shadow-card">
        <h2 className="flex items-center gap-2 text-xl font-extrabold text-white">
          <PlusIcon className="h-5 w-5 text-amber-glow" />
          {t.addReminder}
        </h2>
        <div className="mt-5 grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <label htmlFor="reminder-title" className={labelCls}>{t.reminderTitle}</label>
            <input
              id="reminder-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={t.reminderTitlePh}
              className={inputCls}
              required
            />
          </div>
          <div>
            <label htmlFor="reminder-person" className={labelCls}>{t.forWhom}</label>
            <select
              id="reminder-person"
              value={personId}
              onChange={(e) => setPersonId(e.target.value)}
              className={selectCls}
            >
              <option value="">{t.everyone}</option>
              {family.map((m) => (
                <option key={m.id} value={m.id}>
                  {displayName(m, uiLang)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="reminder-due" className={labelCls}>{t.when}</label>
            <input
              id="reminder-due"
              type="datetime-local"
              value={due}
              onChange={(e) => setDue(e.target.value)}
              className={inputCls}
              required
            />
          </div>
        </div>
        {formError && (
          <p role="alert" className="mt-4 rounded-2xl border border-amber-glow/35 bg-amber-glow/10 px-4 py-2.5 text-base font-medium text-amber-glow">
            {formError}
          </p>
        )}
        <button type="submit" disabled={saving || !title.trim()} className={`${primaryBtn} mt-5`}>
          <PlusIcon />
          {t.add}
        </button>
      </form>

      {!loading && reminders.length > 0 && (
        <div className="mt-6 flex items-center gap-2">
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t.searchRemindersPh}
            aria-label={t.searchRemindersPh}
            className={inputCls}
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch("")}
              className="glass min-h-12 shrink-0 rounded-full px-4 text-sm font-bold text-white hover:bg-white/15"
            >
              {t.clear}
            </button>
          )}
        </div>
      )}

      {loading ? (
        <CardSkeleton label={t.loading} rows={3} />
      ) : upcomingList.length === 0 && pastOrDoneList.length === 0 ? (
        q ? (
          <p className="glass mt-6 rounded-3xl p-8 text-center text-lg text-ink-muted">{t.noMatches}</p>
        ) : (
          <EmptyState icon={<BellIcon className="h-7 w-7" />} title={t.remindersEmpty} sub={t.remindersEmptySub} tone="amber" />
        )
      ) : (
        <div className="mt-6 flex flex-col gap-6">
          <div>
            <p className={`text-ink-muted ${eyebrowCls(uiLang)}`}>{t.upcoming}</p>
            {upcomingList.length === 0 ? (
              <div className="mt-3">
                <EmptyState icon={<BellIcon className="h-7 w-7" />} title={t.remindersEmpty} sub={t.remindersEmptySub} tone="amber" />
              </div>
            ) : (
              <ul className="mt-3 flex flex-col gap-3">
                {upcomingList.map((r) => {
                  const person = memberById(r.person_id);
                  return (
                    <li
                      key={r.id}
                      className="glass flex flex-wrap items-center gap-4 rounded-3xl px-5 py-4 shadow-card transition sm:flex-nowrap"
                    >
                      {editingId === r.id ? (
                        <form onSubmit={(e) => void saveEdit(e, r)} className="w-full space-y-3">
                          <input
                            type="text"
                            value={editTitle}
                            onChange={(e) => setEditTitle(e.target.value)}
                            aria-label={t.reminderTitle}
                            className={inputCls}
                            required
                          />
                          <div className="grid gap-3 sm:grid-cols-2">
                            <select
                              value={editPersonId}
                              onChange={(e) => setEditPersonId(e.target.value)}
                              aria-label={t.forWhom}
                              className={selectCls}
                            >
                              <option value="">{t.everyone}</option>
                              {family.map((m) => (
                                <option key={m.id} value={m.id}>
                                  {displayName(m, uiLang)}
                                </option>
                              ))}
                            </select>
                            <input
                              type="datetime-local"
                              value={editDue}
                              onChange={(e) => setEditDue(e.target.value)}
                              aria-label={t.when}
                              className={inputCls}
                              required
                            />
                          </div>
                          {editError && (
                            <p role="alert" className="text-sm font-semibold text-amber-glow">{editError}</p>
                          )}
                          <div className="flex flex-wrap justify-end gap-2">
                            <button
                              type="button"
                              onClick={() => setEditingId(null)}
                              className="min-h-11 rounded-full bg-white/10 px-4 text-sm font-bold text-white hover:bg-white/20"
                            >
                              {t.cancel}
                            </button>
                            <button
                              type="submit"
                              disabled={saving || !editTitle.trim()}
                              className="min-h-11 rounded-full bg-white px-5 text-sm font-bold text-night hover:bg-amber-glow disabled:opacity-50"
                            >
                              {t.save}
                            </button>
                          </div>
                        </form>
                      ) : (
                        <>
                          <button
                            type="button"
                            role="checkbox"
                            aria-checked={r.done}
                            aria-label={`${t.markDone}: ${r.title}`}
                            onClick={() => void toggle(r)}
                            className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full border-2 border-white/30 text-transparent transition hover:border-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                          >
                            <CheckIcon className="h-6 w-6" />
                          </button>
                          <div className="min-w-0 flex-1">
                            <p className="break-words text-xl font-bold leading-snug text-white [overflow-wrap:anywhere]">{r.title}</p>
                            <p className="mt-0.5 text-base text-ink-muted">
                              {formatDue(r.due_at, uiLang)}
                              {person ? ` · ${displayName(person, uiLang)}` : ` · ${t.everyone}`}
                            </p>
                          </div>
                          {confirmDeleteId === r.id ? (
                            <div
                              role="group"
                              aria-label={`${t.confirmRemove}: ${r.title}`}
                              className="flex w-full shrink-0 flex-wrap items-center justify-end gap-2 sm:w-auto"
                            >
                              <span className="text-sm font-semibold text-rose-200">{t.confirmRemove}</span>
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteId(null)}
                                className="min-h-11 rounded-full bg-white/10 px-3.5 text-sm font-bold text-white hover:bg-white/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                              >
                                {t.cancel}
                              </button>
                              <button
                                type="button"
                                onClick={() => void remove(r)}
                                className="min-h-11 rounded-full bg-rose-500 px-3.5 text-sm font-bold text-white hover:bg-rose-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
                              >
                                {t.delete}
                              </button>
                            </div>
                          ) : (
                            <div className="flex shrink-0 items-center gap-1">
                              <button
                                type="button"
                                aria-label={`${t.edit}: ${r.title}`}
                                onClick={() => startEdit(r)}
                                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white/60 transition hover:bg-white/10 hover:text-white active:scale-95"
                              >
                                <EditIcon className="h-5 w-5" />
                              </button>
                              <button
                                type="button"
                                aria-label={`${t.delete}: ${r.title}`}
                                onClick={() => setConfirmDeleteId(r.id)}
                                className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full text-white/60 transition hover:bg-rose-500/15 hover:text-rose-300 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
                              >
                                <TrashIcon />
                              </button>
                            </div>
                          )}
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {pastOrDoneList.length > 0 && (
            <div>
              <p className={`text-ink-muted ${eyebrowCls(uiLang)}`}>{t.pastOrDone}</p>
              <ul className="mt-3 flex flex-col gap-3">
                {pastOrDoneList.map((r) => {
                  const person = memberById(r.person_id);
                  return (
                    <li
                      key={r.id}
                      className="glass flex flex-wrap items-center gap-4 rounded-3xl px-5 py-4 opacity-60 shadow-card transition sm:flex-nowrap"
                    >
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={r.done}
                        aria-label={`${t.markDone}: ${r.title}`}
                        onClick={() => void toggle(r)}
                        className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-full border-2 transition active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow ${
                          r.done
                            ? "border-pine bg-pine text-night"
                            : "border-white/30 text-transparent hover:border-amber-glow"
                        }`}
                      >
                        <CheckIcon className="h-6 w-6" />
                      </button>
                      <div className="min-w-0 flex-1">
                        <p className={`break-words text-xl font-bold leading-snug text-white [overflow-wrap:anywhere] ${r.done ? "line-through" : ""}`}>
                          {r.title}
                        </p>
                        <p className="mt-0.5 text-base text-ink-muted">
                          {formatDue(r.due_at, uiLang)}
                          {person ? ` · ${displayName(person, uiLang)}` : ` · ${t.everyone}`}
                        </p>
                      </div>
                      {confirmDeleteId === r.id ? (
                        <div
                          role="group"
                          aria-label={`${t.confirmRemove}: ${r.title}`}
                          className="flex w-full shrink-0 flex-wrap items-center justify-end gap-2 sm:w-auto"
                        >
                          <span className="text-sm font-semibold text-rose-200">{t.confirmRemove}</span>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(null)}
                            className="min-h-11 rounded-full bg-white/10 px-3.5 text-sm font-bold text-white hover:bg-white/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                          >
                            {t.cancel}
                          </button>
                          <button
                            type="button"
                            onClick={() => void remove(r)}
                            className="min-h-11 rounded-full bg-rose-500 px-3.5 text-sm font-bold text-white hover:bg-rose-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
                          >
                            {t.delete}
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          aria-label={`${t.delete}: ${r.title}`}
                          onClick={() => setConfirmDeleteId(r.id)}
                          className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full text-white/60 transition hover:bg-rose-500/15 hover:text-rose-300 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
                        >
                          <TrashIcon />
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

/* -------------------------------- Messages -------------------------------- */

function MessagesView({
  t,
  uiLang,
  family,
  selectedPerson,
  setSelectedPersonId,
  thread,
  setMessages,
  loading,
  avatar,
  onError,
  error,
  errorTitle,
  errorSub,
  clearError,
}: {
  t: T;
  uiLang: UiLang;
  family: FamilyMember[];
  selectedPerson: FamilyMember | null;
  setSelectedPersonId: (id: number) => void;
  thread: FamilyMessage[];
  setMessages: React.Dispatch<React.SetStateAction<FamilyMessage[]>>;
  loading: boolean;
  avatar: (m: FamilyMember, size?: string) => React.ReactNode;
  onError: (err: unknown) => void;
  error: AppError | null;
  errorTitle: string;
  errorSub: string | null;
  clearError: () => void;
}) {
  const [draft, setDraft] = useState(() => readStorage(STORAGE_KEYS.msgDraft));
  const [sending, setSending] = useState(false);
  const [msgSearch, setMsgSearch] = useState("");
  const [confirmMsgId, setConfirmMsgId] = useState<number | null>(null);
  const [translatingIds, setTranslatingIds] = useState<Record<number, boolean>>({});
  const [translateErrors, setTranslateErrors] = useState<Record<number, string>>({});

  // Reply bridge (English -> Hindi/Marathi preview only; does not save as message row)
  const [bridgeDraft, setBridgeDraft] = useState(() => readStorage(STORAGE_KEYS.bridgeDraft));
  const [bridgeTarget, setBridgeTarget] = useState<"hi-IN" | "mr-IN">("mr-IN");
  const [bridgeResult, setBridgeResult] = useState("");
  const [bridgeLoading, setBridgeLoading] = useState(false);
  const [bridgeSpeakState, setBridgeSpeakState] = useState<"idle" | "loading" | "playing" | "error">("idle");
  const [bridgeError, setBridgeError] = useState<string | null>(null);
  const bridgeSpeaking = bridgeSpeakState === "loading";

  useEffect(() => {
    writeStorage(STORAGE_KEYS.msgDraft, draft);
  }, [draft]);

  useEffect(() => {
    writeStorage(STORAGE_KEYS.bridgeDraft, bridgeDraft);
  }, [bridgeDraft]);

  const msgQuery = msgSearch.trim().toLowerCase();
  const visibleThread = msgQuery
    ? thread.filter(
        (m) =>
          m.body.toLowerCase().includes(msgQuery) ||
          (m.translated_text ?? "").toLowerCase().includes(msgQuery),
      )
    : thread;

  async function handleTranslateMessage(m: FamilyMessage) {
    setTranslatingIds((prev) => ({ ...prev, [m.id]: true }));
    setTranslateErrors((prev) => {
      const next = { ...prev };
      delete next[m.id];
      return next;
    });
    try {
      const updated = await translateMessage(m.id);
      setMessages((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
    } catch (err) {
      const msg = err instanceof Error ? err.message : t.translateFailed;
      setTranslateErrors((prev) => ({ ...prev, [m.id]: msg || t.translateFailed }));
    } finally {
      setTranslatingIds((prev) => ({ ...prev, [m.id]: false }));
    }
  }

  async function handleBridgeTranslate(e?: React.FormEvent) {
    e?.preventDefault();
    const text = bridgeDraft.trim();
    if (!text || bridgeLoading) return;
    setBridgeLoading(true);
    setBridgeError(null);
    setBridgeResult("");
    try {
      const res = await translateText(text, "en-IN", bridgeTarget);
      setBridgeResult(res.translated_text);
    } catch (err) {
      setBridgeError(err instanceof Error ? err.message : t.translateFailed);
    } finally {
      setBridgeLoading(false);
    }
  }

  async function handleBridgeSpeak() {
    if (!bridgeResult || bridgeSpeakState === "loading") return;
    setBridgeSpeakState("loading");
    setBridgeError(null);
    try {
      const speech = await speakText(bridgeResult, bridgeTarget);
      const audio = new Audio(`data:audio/${speech.audio_format || "wav"};base64,${speech.audio_base64}`);
      audio.onended = () => setBridgeSpeakState("idle");
      audio.onerror = () => {
        setBridgeSpeakState("error");
        setBridgeError(t.replyBridgeSpeakError);
      };
      setBridgeSpeakState("playing");
      await audio.play();
    } catch {
      setBridgeSpeakState("error");
      setBridgeError(t.replyBridgeSpeakError);
    }
  }

  async function send(e: React.FormEvent) {
    e.preventDefault();
    const body = draft.trim();
    if (!body || !selectedPerson || sending) return;
    setSending(true);
    try {
      const created = await createMessage({
        person_id: selectedPerson.id,
        body,
        language: LANG_CODE[uiLang],
        direction: "out",
      });
      setMessages((prev) => [...prev, created]);
      setDraft("");
      // Speak it in the recipient's language (Mayura translation lands Day 3).
      try {
        const speech = await speakText(body, selectedPerson.language);
        playBase64Audio(speech.audio_base64, speech.audio_format);
      } catch (err) {
        onError(err);
      }
    } catch (err) {
      onError(err);
    } finally {
      setSending(false);
    }
  }

  async function remove(m: FamilyMessage) {
    try {
      await deleteMessage(m.id);
      setMessages((prev) => prev.filter((x) => x.id !== m.id));
      setConfirmMsgId(null);
    } catch (err) {
      onError(err);
    }
  }

  return (
    <section aria-label={t.messages} className="rise-in mx-auto max-w-3xl">
      <h1 className="flex items-center gap-3 text-4xl font-extrabold tracking-tight text-white sm:text-5xl">
        <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-pine-deep to-pine text-white shadow-lg shadow-pine/30">
          <MessageIcon className="h-7 w-7" />
        </span>
        {t.messages}
      </h1>

      <p className={`mt-7 text-ink-muted ${eyebrowCls(uiLang)}`}>{t.choosePerson}</p>
      {loading ? (
        <div role="status" aria-label={t.loading} className="mt-3 flex flex-wrap gap-2.5">
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className="skeleton h-14 w-32 rounded-full" />
          ))}
        </div>
      ) : (
        <ul className="mt-3 flex flex-wrap gap-2.5" aria-label={t.choosePerson}>
          {family.map((member) => {
            const active = selectedPerson?.id === member.id;
            return (
              <li key={member.id}>
                <button
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedPersonId(member.id)}
                  className={`flex min-h-14 items-center gap-3 rounded-full py-1.5 pl-1.5 pr-5 text-lg font-bold transition active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pine ${
                    active
                      ? "bg-white text-night shadow-lg"
                      : "glass text-white/80 hover:bg-white/[0.1] hover:text-white"
                  }`}
                >
                  {avatar(member, "h-11 w-11 text-base")}
                  {displayName(member, uiLang)}
                </button>
              </li>
            );
          })}
          </ul>
      )}

      <ErrorCard error={error} errorTitle={errorTitle} errorSub={errorSub} retryLabel={t.retry} clearError={clearError} />

      <div className="glass mt-6 rounded-3xl p-6 shadow-card">
        {selectedPerson && (
          <p className="flex items-center gap-3 border-b border-line pb-4">
            {avatar(selectedPerson)}
            <span>
              <span className="block text-xl font-extrabold leading-tight text-white">
                {displayName(selectedPerson, uiLang)}
              </span>
              <span className="block text-base text-ink-muted">
                {displayRelation(selectedPerson, uiLang)} ·{" "}
                {lastTalkedLabel(selectedPerson.last_talked_at, uiLang)}
              </span>
            </span>
          </p>
        )}

        {thread.length > 0 && (
          <div className="mt-4 flex items-center gap-2">
            <input
              type="search"
              value={msgSearch}
              onChange={(e) => setMsgSearch(e.target.value)}
              placeholder={t.searchMessagesPh}
              aria-label={t.searchMessagesPh}
              className={inputCls}
            />
            {msgSearch && (
              <button
                type="button"
                onClick={() => setMsgSearch("")}
                className="glass min-h-12 shrink-0 rounded-full px-4 text-sm font-bold text-white hover:bg-white/15"
              >
                {t.clear}
              </button>
            )}
          </div>
        )}

        {family.filter((m) => m.relation.trim().toLowerCase() !== "you").length === 0 ? (
          <div className="py-10 text-center">
            <UsersIcon className="mx-auto h-8 w-8 text-amber-glow" />
            <p className="mt-3 text-lg font-bold text-white">{t.familyEmptyTitle}</p>
            <p className="mt-1 text-base text-ink-muted">{t.noFamilyMessages}</p>
            <a
              href="#/family"
              className="mt-4 inline-flex min-h-12 items-center gap-2 rounded-full bg-white px-6 text-base font-bold text-night transition hover:bg-amber-glow"
            >
              <PlusIcon className="h-5 w-5" />
              {t.addFamilyCta}
            </a>
          </div>
        ) : thread.length === 0 ? (
          <p className="py-10 text-center text-lg text-ink-muted">{t.noThread}</p>
        ) : visibleThread.length === 0 ? (
          <p className="py-10 text-center text-lg text-ink-muted">{t.noMatches}</p>
        ) : (
          <ul className="flex flex-col gap-4 py-6" aria-label={t.messages}>
            {visibleThread.map((m) => (
              <li key={m.id} className={`flex flex-wrap items-end gap-2 sm:flex-nowrap ${m.direction === "out" ? "justify-end" : "justify-start"}`}>
                {m.direction === "in" && selectedPerson && avatar(selectedPerson, "h-9 w-9 text-sm")}
                <div
                  className={`group relative min-w-0 max-w-[85%] rounded-3xl px-5 py-3.5 shadow-lg ${
                    m.direction === "out"
                      ? "rounded-br-lg bg-gradient-to-br from-saffron to-rose-500 text-white"
                      : "glass-strong rounded-bl-lg text-white"
                  }`}
                >
                  <p className="break-words text-xl font-medium leading-snug [overflow-wrap:anywhere]">{m.body}</p>
                  {m.translated_text && m.translated_from !== "en-IN" ? (
                    <div
                      className={`mt-2.5 border-t pt-2 ${
                        m.direction === "out" ? "border-white/25" : "border-line-strong"
                      }`}
                    >
                      <p className="break-words text-base leading-snug text-white/95 [overflow-wrap:anywhere]">{m.translated_text}</p>
                      <p
                        className={`mt-1 flex items-center gap-1 text-xs font-semibold ${
                          m.direction === "out" ? "text-white/80" : "text-pine"
                        }`}
                      >
                        <GlobeIcon className="h-3.5 w-3.5 shrink-0" />
                        {t.translatedByMayura}
                      </p>
                    </div>
                  ) : m.language !== "en-IN" || /[\u0900-\u097F]/.test(m.body) ? (
                    <div className="mt-2">
                      <button
                        type="button"
                        disabled={!!translatingIds[m.id]}
                        onClick={() => void handleTranslateMessage(m)}
                        className={`inline-flex min-h-10 items-center gap-1.5 rounded-full px-3 text-sm font-bold transition active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow disabled:opacity-60 ${
                          m.direction === "out"
                            ? "bg-white/20 text-white hover:bg-white/30"
                            : "bg-white/10 text-pine hover:bg-white/15"
                        }`}
                      >
                        {translatingIds[m.id] ? (
                          <SpinnerIcon className="h-4 w-4" />
                        ) : (
                          <GlobeIcon className="h-4 w-4" />
                        )}
                        {translatingIds[m.id] ? t.translating : t.translateBtn}
                      </button>
                      {translateErrors[m.id] && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-rose-200" role="alert">
                          <span>{t.translateFailed}</span>
                          <button
                            type="button"
                            onClick={() => void handleTranslateMessage(m)}
                            className="font-bold underline hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                          >
                            {t.retry}
                          </button>
                        </div>
                      )}
                    </div>
                  ) : null}
                  <p className={`mt-1 text-sm ${m.direction === "out" ? "text-white/80" : "text-ink-muted"}`}>
                    {formatDue(m.created_at, uiLang)}
                  </p>
                </div>
                {confirmMsgId === m.id ? (
                  <div
                    role="group"
                    aria-label={`${t.confirmRemove}: ${m.body}`}
                    className="flex w-full shrink-0 flex-wrap items-center justify-end gap-2 sm:w-auto"
                  >
                    <span className="text-xs font-semibold text-rose-200">{t.confirmRemove}</span>
                    <button
                      type="button"
                      onClick={() => setConfirmMsgId(null)}
                      className="min-h-10 rounded-full bg-white/10 px-3 text-xs font-bold text-white hover:bg-white/20"
                    >
                      {t.cancel}
                    </button>
                    <button
                      type="button"
                      onClick={() => void remove(m)}
                      className="min-h-10 rounded-full bg-rose-500 px-3 text-xs font-bold text-white hover:bg-rose-400"
                    >
                      {t.delete}
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    aria-label={`${t.delete}: ${m.body}`}
                    onClick={() => setConfirmMsgId(m.id)}
                    className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white/55 transition hover:bg-rose-500/15 hover:text-rose-300 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
                  >
                    <TrashIcon className="h-5 w-5" />
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}

        <form
          onSubmit={send}
          className="glass-strong flex items-center gap-2 rounded-[2rem] p-2 transition focus-within:border-pine/55 focus-within:ring-2 focus-within:ring-pine/40 sm:p-2.5"
        >
          <input
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={
              selectedPerson
                ? uiLang === "en"
                  ? `${t.sendTo} ${displayName(selectedPerson, uiLang)}…`
                  : `${displayName(selectedPerson, uiLang)} ${t.sendTo}…`
                : t.messagePh
            }
            aria-label={t.messagePh}
            className="min-h-14 min-w-0 flex-1 bg-transparent px-4 text-xl text-white placeholder:text-white/50 focus:outline-none"
          />
          <button
            type="submit"
            disabled={sending || !draft.trim() || !selectedPerson}
            aria-label={t.send}
            className="flex h-14 shrink-0 items-center gap-2 rounded-full bg-white px-5 text-lg font-bold text-night shadow transition hover:bg-amber-glow active:scale-95 disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
          >
            <SendIcon className="h-5 w-5" />
            <span className="hidden sm:inline">{t.send}</span>
          </button>
        </form>
      </div>

      {/* ---------- Reply Bridge (English -> Hindi/Marathi preview + Bulbul speak) ---------- */}
      <div className="glass mt-6 rounded-3xl p-6 shadow-card">
        <div className="flex items-start gap-3">
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-[#5b6cf0] to-[#9b51e0] text-white shadow-lg shadow-[#5b6cf0]/25">
            <GlobeIcon className="h-5 w-5" />
          </span>
          <div className="min-w-0">
            <h2 className="text-xl font-extrabold text-white">{t.replyBridgeTitle}</h2>
            <p className="mt-0.5 text-base text-ink-muted">{t.replyBridgeSub}</p>
          </div>
        </div>

        <form onSubmit={handleBridgeTranslate} className="mt-5 space-y-4">
          <input
            type="text"
            value={bridgeDraft}
            onChange={(e) => {
              setBridgeDraft(e.target.value);
              setBridgeResult("");
              setBridgeSpeakState("idle");
              setBridgeError(null);
            }}
            placeholder={t.replyBridgePh}
            aria-label={t.replyBridgeTitle}
            className={inputCls}
          />
          <div className="flex flex-wrap items-center gap-3">
            <div role="group" aria-label={t.replyBridgeLang} className="glass flex rounded-full p-1">
              {(["hi-IN", "mr-IN"] as const).map((code) => {
                const active = bridgeTarget === code;
                return (
                  <button
                    key={code}
                    type="button"
                    aria-pressed={active}
                    onClick={() => {
                      setBridgeTarget(code);
                      setBridgeResult("");
                      setBridgeError(null);
                    }}
                    className={`min-h-11 rounded-full px-4 text-base font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow ${
                      active ? "bg-white text-night shadow" : "text-white/75 hover:bg-white/10 hover:text-white"
                    }`}
                  >
                    {code === "hi-IN" ? "हिन्दी" : "मराठी"}
                  </button>
                );
              })}
            </div>

            <button
              type="submit"
              disabled={bridgeLoading || !bridgeDraft.trim()}
              className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full bg-white px-6 text-base font-bold text-night shadow transition hover:bg-amber-glow active:scale-95 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
            >
              {bridgeLoading ? <SpinnerIcon className="h-5 w-5" /> : <GlobeIcon className="h-5 w-5" />}
              {bridgeLoading ? t.translating : t.replyBridgeTranslate}
            </button>
          </div>
        </form>

        {bridgeError && (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-glow/30 bg-amber-glow/[0.08] px-4 py-3 text-base text-white"
          >
            <span>{bridgeError}</span>
            <button
              type="button"
              onClick={() => void handleBridgeTranslate()}
              className="min-h-10 rounded-full bg-white px-4 text-sm font-bold text-night hover:bg-amber-glow focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
            >
              {t.retry}
            </button>
          </div>
        )}

        {bridgeResult && (
          <div className="glass-strong mt-4 rounded-2xl p-4">
            <p className="flex items-center gap-1.5 text-xs font-bold text-pine">
              <GlobeIcon className="h-3.5 w-3.5" />
              {t.translatedByMayura}
            </p>
            <p className="mt-1.5 text-xl font-semibold leading-snug text-white">{bridgeResult}</p>
            <button
              type="button"
              disabled={bridgeSpeaking}
              onClick={() => void handleBridgeSpeak()}
              className="mt-3 inline-flex min-h-12 items-center gap-2 rounded-full bg-gradient-to-r from-saffron to-rose-500 px-5 text-base font-bold text-white shadow-lg shadow-saffron/25 transition hover:brightness-110 active:scale-95 disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
            >
              {bridgeSpeakState === "loading" ? (
                <SpinnerIcon className="h-5 w-5" />
              ) : bridgeSpeakState === "playing" ? (
                <Waveform />
              ) : (
                <PlayIcon />
              )}
              {bridgeSpeakState === "loading"
                ? t.replyBridgeLoading
                : bridgeSpeakState === "playing"
                  ? t.replyBridgePlaying
                  : bridgeSpeakState === "error"
                    ? t.retry
                    : t.replyBridgeSpeak}
            </button>
          </div>
        )}

        <p className="mt-4 text-sm text-ink-muted">{t.replyBridgeNote}</p>
      </div>
    </section>
  );
}

/* --------------------------------- Family --------------------------------- */

function FamilyView({
  t,
  uiLang,
  family,
  setFamily,
  loading,
  avatar,
  onMarkTalked,
  onMemberDeleted,
  openThread,
  onError,
}: {
  t: T;
  uiLang: UiLang;
  family: FamilyMember[];
  setFamily: React.Dispatch<React.SetStateAction<FamilyMember[]>>;
  loading: boolean;
  avatar: (m: FamilyMember, size?: string) => React.ReactNode;
  onMarkTalked: (m: FamilyMember) => Promise<void>;
  onMemberDeleted: (memberId: number) => void;
  openThread: (personId: number) => void;
  onError: (err: unknown) => void;
}) {
  const [name, setName] = useState("");
  const [relation, setRelation] = useState("");
  const [memberLang, setMemberLang] = useState("hi-IN");
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirmingId, setConfirmingId] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editRelation, setEditRelation] = useState("");
  const [editLang, setEditLang] = useState("hi-IN");
  const [editError, setEditError] = useState<string | null>(null);

  function startEdit(m: FamilyMember) {
    setEditingId(m.id);
    setEditName(m.name);
    setEditRelation(m.relation);
    setEditLang(m.language);
    setEditError(null);
    setConfirmingId(null);
  }

  async function saveEdit(e: React.FormEvent, m: FamilyMember) {
    e.preventDefault();
    const clean = editName.trim();
    if (!clean || !editRelation.trim() || saving) return;
    if (family.some((x) => x.id !== m.id && x.name.trim().toLowerCase() === clean.toLowerCase())) {
      setEditError(`${clean} ${t.duplicateFamilyMsg}`);
      return;
    }
    setSaving(true);
    setEditError(null);
    try {
      const updated = await updateFamilyMember(m.id, {
        name: clean,
        relation: editRelation.trim(),
        language: editLang,
      });
      setFamily((prev) => prev.map((x) => (x.id === updated.id ? updated : x)));
      setEditingId(null);
    } catch (err) {
      const isDup = err instanceof ApiError && err.code === "duplicate_family_member";
      setEditError(isDup ? `${clean} ${t.duplicateFamilyMsg}` : err instanceof Error ? err.message : t.errorTitle);
    } finally {
      setSaving(false);
    }
  }

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const clean = name.trim();
    if (!clean || !relation.trim() || saving) return;
    if (family.some((x) => x.name.trim().toLowerCase() === clean.toLowerCase())) {
      setFormError(`${clean} ${t.duplicateFamilyMsg}`);
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const created = await createFamilyMember({
        name: clean,
        relation: relation.trim(),
        language: memberLang,
      });
      setFamily((prev) => [...prev, created]);
      setName("");
      setRelation("");
    } catch (err) {
      const isDup = err instanceof ApiError && err.code === "duplicate_family_member";
      setFormError(isDup ? `${clean} ${t.duplicateFamilyMsg}` : err instanceof Error ? err.message : t.errorTitle);
    } finally {
      setSaving(false);
    }
  }

  async function remove(member: FamilyMember) {
    try {
      await deleteFamilyMember(member.id);
      setFamily((prev) => prev.filter((m) => m.id !== member.id));
      onMemberDeleted(member.id);
      setConfirmingId(null);
    } catch (err) {
      onError(err);
    }
  }

  const isDupAdd = Boolean(
    name.trim() &&
      family.some((x) => x.name.trim().toLowerCase() === name.trim().toLowerCase()),
  );
  const liveDupAddMsg = isDupAdd ? `${name.trim()} ${t.duplicateFamilyMsg}` : null;
  const isDupEdit = Boolean(
    editingId !== null &&
      editName.trim() &&
      family.some(
        (x) =>
          x.id !== editingId &&
          x.name.trim().toLowerCase() === editName.trim().toLowerCase(),
      ),
  );
  const liveDupEditMsg = isDupEdit ? `${editName.trim()} ${t.duplicateFamilyMsg}` : null;

  return (
    <section aria-label={t.familyCircle} className="rise-in mx-auto max-w-3xl">
      <h1 className="flex items-center gap-3 text-4xl font-extrabold tracking-tight text-white sm:text-5xl">
        <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-amber-glow to-saffron text-white shadow-lg shadow-saffron/35">
          <UsersIcon className="h-7 w-7" />
        </span>
        {t.familyCircle}
      </h1>

      {loading ? (
        <GridSkeleton label={t.loading} count={4} />
      ) : (
        <>
          {family.filter((m) => m.relation.trim().toLowerCase() !== "you").length === 0 && (
            <div className="glass mt-6 rounded-3xl p-6 text-center shadow-card">
              <p className="text-xl font-extrabold text-white">{t.familyEmptyTitle}</p>
              <p className="mt-1 text-base text-ink-soft">{t.familyEmptySub}</p>
            </div>
          )}
          <ul className="mt-8 grid gap-4 sm:grid-cols-2">
          {family.map((member) => {
            const talkedToday = daysSince(member.last_talked_at) === 0;
            const confirming = confirmingId === member.id;
            const isSelf =
              member.relation.trim().toLowerCase() === "you" ||
              member.name.trim().toLowerCase() === "jivhesh";
            return (
              <li key={member.id} className="glass min-w-0 rounded-3xl p-6 shadow-card transition duration-300 hover:-translate-y-0.5 hover:bg-white/[0.07]">
                {editingId === member.id ? (
                  <form onSubmit={(e) => void saveEdit(e, member)} className="space-y-3">
                    <input
                      type="text"
                      value={editName}
                      onChange={(e) => {
                        setEditName(e.target.value);
                        if (editError) setEditError(null);
                      }}
                      aria-label={t.memberName}
                      className={inputCls}
                      required
                    />
                    <input
                      type="text"
                      value={editRelation}
                      onChange={(e) => setEditRelation(e.target.value)}
                      aria-label={t.relation}
                      className={inputCls}
                      required
                    />
                    <select
                      value={editLang}
                      onChange={(e) => setEditLang(e.target.value)}
                      aria-label={t.language}
                      className={selectCls}
                    >
                      <option value="hi-IN">हिन्दी</option>
                      <option value="mr-IN">मराठी</option>
                      <option value="en-IN">English</option>
                    </select>
                    {(liveDupEditMsg || editError) && (
                      <p role="alert" className="text-sm font-semibold text-amber-glow">{liveDupEditMsg || editError}</p>
                    )}
                    <div className="flex flex-wrap justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setEditingId(null)}
                        className="min-h-11 rounded-full bg-white/10 px-4 text-sm font-bold text-white hover:bg-white/20"
                      >
                        {t.cancel}
                      </button>
                      <button
                        type="submit"
                        disabled={saving || !editName.trim() || !editRelation.trim()}
                        className="min-h-11 rounded-full bg-white px-5 text-sm font-bold text-night hover:bg-amber-glow disabled:opacity-50"
                      >
                        {t.save}
                      </button>
                    </div>
                  </form>
                ) : (
                  <>
                    <div className="flex items-start gap-4">
                      {avatar(member, "h-16 w-16 text-2xl")}
                      <div className="min-w-0 flex-1">
                        <p className="break-words text-2xl font-extrabold leading-tight text-white [overflow-wrap:anywhere]">
                          {displayName(member, uiLang)}
                        </p>
                        <p className="break-words text-base text-ink-muted">
                          {displayRelation(member, uiLang)} ·{" "}
                          {lastTalkedLabel(member.last_talked_at, uiLang)}
                        </p>
                        <span className="mt-1.5 inline-block rounded-full bg-white/10 px-2.5 py-0.5 text-xs font-semibold text-ink-soft">
                          {langBadgeLabel(member.language)}
                        </span>
                      </div>
                      {!confirming && (
                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            aria-label={`${t.edit}: ${displayName(member, uiLang)}`}
                            onClick={() => startEdit(member)}
                            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white/55 transition hover:bg-white/10 hover:text-white active:scale-95"
                          >
                            <EditIcon className="h-5 w-5" />
                          </button>
                          {!isSelf && (
                            <button
                              type="button"
                              aria-label={`${t.remove}: ${displayName(member, uiLang)}`}
                              onClick={() => setConfirmingId(member.id)}
                              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white/55 transition hover:bg-rose-500/15 hover:text-rose-300 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
                            >
                              <TrashIcon />
                            </button>
                          )}
                        </div>
                      )}
                    </div>

                    {confirming ? (
                      <div
                        role="group"
                        aria-label={`${t.confirmRemove}: ${displayName(member, uiLang)}`}
                        className="mt-5 flex flex-wrap items-center gap-2.5"
                      >
                        <p className="w-full text-lg font-bold text-rose-300">{t.confirmRemove}</p>
                        <p className="w-full text-sm text-ink-soft">{t.confirmRemoveWarn}</p>
                        <button
                          type="button"
                          onClick={() => void remove(member)}
                          className="min-h-12 rounded-full bg-rose-500 px-5 text-lg font-bold text-white transition hover:bg-rose-400 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
                        >
                          {t.remove}
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmingId(null)}
                          className="glass min-h-12 rounded-full px-5 text-lg font-bold text-white transition hover:bg-white/[0.1] active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                        >
                          {t.cancel}
                        </button>
                      </div>
                    ) : (
                      <div className="mt-5 flex flex-wrap gap-2.5">
                        <button
                          type="button"
                          onClick={() => openThread(member.id)}
                          className="inline-flex min-h-12 items-center gap-2 rounded-full bg-white px-5 text-lg font-bold text-night transition hover:bg-amber-glow active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-glow"
                        >
                          <MessageIcon className="h-5 w-5" />
                          {t.nav.messages}
                        </button>
                        <button
                          type="button"
                          disabled={talkedToday}
                          onClick={() => void onMarkTalked(member)}
                          className={`inline-flex min-h-12 items-center gap-2 rounded-full px-5 text-lg font-bold transition active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pine ${
                            talkedToday
                              ? "cursor-default bg-pine/20 text-pine"
                              : "glass text-white hover:bg-white/[0.1]"
                          }`}
                        >
                          {talkedToday ? <CheckIcon className="h-5 w-5" /> : <PhoneIcon className="h-5 w-5" />}
                          {t.spokeToday}
                        </button>
                      </div>
                    )}
                  </>
                )}
              </li>
            );
          })}
          </ul>
        </>
      )}

      <form onSubmit={add} className="glass mt-8 rounded-3xl p-6 shadow-card">
        <h2 className="flex items-center gap-2 text-xl font-extrabold text-white">
          <PlusIcon className="h-5 w-5 text-amber-glow" />
          {t.addMember}
        </h2>
        <div className="mt-5 grid gap-4 sm:grid-cols-3">
          <div>
            <label htmlFor="member-name" className={labelCls}>{t.memberName}</label>
            <input
              id="member-name"
              type="text"
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                if (formError) setFormError(null);
              }}
              placeholder={t.memberNamePh}
              className={inputCls}
              required
            />
          </div>
          <div>
            <label htmlFor="member-relation" className={labelCls}>{t.relation}</label>
            <input
              id="member-relation"
              type="text"
              value={relation}
              onChange={(e) => setRelation(e.target.value)}
              placeholder={t.relationPh}
              className={inputCls}
              required
            />
          </div>
          <div>
            <label htmlFor="member-language" className={labelCls}>{t.language}</label>
            <select
              id="member-language"
              value={memberLang}
              onChange={(e) => setMemberLang(e.target.value)}
              className={selectCls}
            >
              <option value="hi-IN">हिन्दी</option>
              <option value="mr-IN">मराठी</option>
              <option value="en-IN">English</option>
            </select>
          </div>
        </div>
        {(liveDupAddMsg || formError) && (
          <p role="alert" className="mt-4 rounded-2xl border border-amber-glow/35 bg-amber-glow/10 px-4 py-2.5 text-base font-medium text-amber-glow">
            {liveDupAddMsg || formError}
          </p>
        )}
        <button type="submit" disabled={saving || !name.trim() || !relation.trim()} className={`${primaryBtn} mt-5`}>
          <PlusIcon />
          {t.add}
        </button>
      </form>
    </section>
  );
}
