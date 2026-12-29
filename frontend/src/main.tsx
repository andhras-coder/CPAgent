import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

type Job = { id: string; status: string; error: string | null; video_id: string | null; created: number };
type Detail = Job & { events: { at: number; status: string }[] };
type Draft = { title: string; description: string; chapters_reason: string; caption_issue?: string | null; live_eligible?: boolean; can_retry_telugu?: boolean };
type Session = { mode: string; youtube: "mock" | "private-test"; youtube_channel: { channel_id: string; title: string } | null };
type Limits = { max_upload_bytes: number; max_duration_seconds: number; max_width: number; max_height: number };
const terminal = new Set(["COMPLETED", "EXPIRED", "CANCELLED", "FAILED_PERMANENT"]);
const FALLBACK_BYTES = 512_000_000;

class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch("/api" + path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data && typeof data.detail === "string" ? data.detail : "Check the submitted values.";
    throw new ApiError(detail, response.status);
  }
  return data as T;
}

function sendFile(path: string, file: File, progress: (percent: number) => void) {
  return new Promise<void>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", "/api" + path);
    request.upload.onprogress = event => {
      if (event.lengthComputable) progress(Math.floor(event.loaded / event.total * 100));
    };
    request.onload = () => request.status === 200 ? resolve() : reject(new Error("Source upload rejected."));
    request.onerror = () => reject(new Error("Source upload interrupted."));
    request.send(file);
  });
}

const label = (status: string) => status.toLowerCase().replaceAll("_", " ");

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [checking, setChecking] = useState(true);
  const [googleSignIn, setGoogleSignIn] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [captionEditor, setCaptionEditor] = useState(false);
  const [captions, setCaptions] = useState({ en: "", te: "" });
  const [captionVersion, setCaptionVersion] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const active = jobs.find(job => !terminal.has(job.status));
  const current = jobs.find(job => job.id === selected) ?? active ?? jobs[0];
  const maxBytes = limits?.max_upload_bytes ?? FALLBACK_BYTES;
  const maxMinutes = Math.round((limits?.max_duration_seconds ?? 900) / 60);
  const maxHeight = limits?.max_height ?? 1080;

  const report = (failure: unknown) => {
    if (failure instanceof ApiError && failure.status === 401) {
      setSession(null);
      setJobs([]);
      setDetail(null);
      setDraft(null);
      setError("Your session ended. Sign in again.");
      return;
    }
    setError(failure instanceof Error ? failure.message : "Request failed.");
  };

  useEffect(() => {
    Promise.all([
      api<Session>("/me").then(setSession).catch(() => {}),
      api<{ google: boolean }>("/auth/config").then(config => setGoogleSignIn(config.google)),
    ]).catch(() => setError("Could not load sign-in settings.")).finally(() => setChecking(false));
  }, []);

  useEffect(() => {
    if (!session) return;
    api<Limits>("/limits").then(setLimits).catch(() => {});
    let closed = false;
    let timer: number | undefined;
    let delay = 1500;
    const poll = async () => {
      if (document.hidden || closed) return;
      try {
        const updated = await api<Job[]>("/jobs");
        if (closed) return;
        setJobs(updated);
        delay = updated.some(job => !terminal.has(job.status)) ? 1500 : 5000;
      } catch (failure) {
        if (!closed) report(failure);
        delay = Math.min(delay * 2, 30000);
      }
      if (!closed) timer = window.setTimeout(poll, delay);
    };
    const wake = () => { window.clearTimeout(timer); void poll(); };
    wake();
    document.addEventListener("visibilitychange", wake);
    return () => {
      closed = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [session]);

  const currentId = current?.id;
  const currentStatus = current?.status;
  useEffect(() => {
    let closed = false;
    setDetail(null);
    setDraft(null);
    setCaptionEditor(false);
    if (currentId) {
      api<Detail>("/jobs/" + currentId).then(value => { if (!closed) setDetail(value); })
        .catch(failure => { if (!closed) report(failure); });
      if (currentStatus === "AWAITING_APPROVAL") {
        api<Draft>("/jobs/" + currentId + "/preview").then(value => { if (!closed) setDraft(value); })
          .catch(failure => { if (!closed) report(failure); });
      }
    }
    return () => { closed = true; };
  }, [currentId, currentStatus]);

  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await work(); } catch (failure) { report(failure); }
    finally { setBusy(false); }
  }

  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    void action(async () => {
      await api("/auth/login", "POST", { key: values.get("key") });
      setSession(await api<Session>("/me"));
    });
  }

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const file = fields.get("source");
    if (!(file instanceof File) || !file.size || file.size > maxBytes) {
      setError("Choose a file between 1 byte and " + Math.round(maxBytes / 1_000_000) + " MB.");
      return;
    }
    void action(async () => {
      const job = await api<Job>("/jobs/upload-intent", "POST", {
        size: file.size, request_key: crypto.randomUUID(), speech_language: fields.get("speech-language") ?? "auto",
      });
      setSelected(job.id);
      setJobs(previous => [job, ...previous]);
      setProgress(0);
      try {
        await sendFile("/jobs/" + job.id + "/source", file, setProgress);
        await api("/jobs/" + job.id + "/complete-upload", "POST");
      } finally { setProgress(null); }
    });
  }

  function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const live = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "live";
    if (live && !window.confirm("Upload this exact video to the connected YouTube channel as private?")) return;
    void action(async () => {
      await api("/jobs/" + currentId + "/approve", "POST", {
        title: fields.get("title"), description: fields.get("description"),
        made_for_kids: fields.get("kids") === "yes", altered_content: fields.get("altered") === "yes",
        license: fields.get("license"), notify_subscribers: fields.get("notify") === "yes", visibility: "private",
        live_private: live,
        channel_id: live ? session?.youtube_channel?.channel_id : null,
      });
      setJobs(await api<Job[]>("/jobs"));
    });
  }

  function connectYouTube() {
    void action(async () => {
      const result = await api<{ url: string }>("/youtube/connect", "POST");
      window.location.assign(result.url);
    });
  }

  function disconnectYouTube() {
    void action(async () => {
      await api("/youtube/disconnect", "POST");
      setSession(await api<Session>("/me"));
      if (currentId && currentStatus === "AWAITING_APPROVAL") {
        setDraft(await api<Draft>("/jobs/" + currentId + "/preview"));
      }
    });
  }

  function editCaptions() {
    void action(async () => {
      async function load(language: string) {
        if (draft?.caption_issue) return "";
        const result = await fetch("/api/jobs/" + currentId + "/preview/" + language + ".srt");
        if (!result.ok) throw new Error("Could not load the existing caption track.");
        return result.text();
      }
      const [en, te] = await Promise.all([load("en"), load("te")]);
      setCaptions({ en, te });
      setCaptionEditor(true);
    });
  }

  function saveCaptions(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void action(async () => {
      setDraft(await api<Draft>("/jobs/" + currentId + "/captions", "PUT", captions));
      setCaptionVersion(version => version + 1);
      setCaptionEditor(false);
    });
  }

  function allowRetry() {
    if (!window.confirm("Only do this if you checked YouTube Studio and the video is not there. Allow another upload of this file?")) return;
    void action(async () => {
      await api("/jobs/" + current.id + "/reset-attempt", "POST", { confirmed_not_uploaded: true });
      setError("Upload attempt cleared. Upload the same file again to retry.");
      setJobs(await api<Job[]>("/jobs"));
    });
  }

  const workspaceDescription = session?.mode === "mock"
    ? "Generate sample captions and simulate a private upload."
    : session?.youtube === "private-test"
      ? "Prepare captions and thumbnails, then review your video for a private YouTube upload."
      : "Prepare captions and thumbnails with offline media processing.";

  return <main>
    <header><a href="/" className="brand"><span className="brand-mark" aria-hidden="true" />CreatorPilot</a>{session && <button className="outline" onClick={() => void action(async () => {
      await api("/auth/logout", "POST");
      setSession(null);
      setJobs([]);
    })}>Sign out</button>}</header>
    {error && <p className="error" role="alert">{error}</p>}
    {checking ? <p role="status">Checking session…</p> : !session ? <div className="stage signin-stage"><section className="signin">
      <h1>{googleSignIn ? "Sign in to CreatorPilot" : "Owner sign-in"}</h1>
      {googleSignIn ? <button disabled={busy} onClick={() => void action(async () => {
        const result = await api<{ url: string }>("/auth/google", "POST");
        window.location.assign(result.url);
      })}>Continue with Google</button> :
        <form onSubmit={signIn}><label>Local access key<input name="key" type="password" required /></label>
          <button disabled={busy}>Sign in</button></form>}
    </section><WorkspaceIllustration /></div> : <>
      <div className="stage intro">
        <div className="intro-copy"><h1>Video workspace</h1><p>{workspaceDescription}</p>
          <a className="stage-link" href="#upload-video">Go to upload <span aria-hidden="true">↓</span></a>
        </div>
        <WorkspaceIllustration />
      </div>
      {session.youtube === "private-test" && <section className="channel">
        <div>
        <h2>YouTube channel</h2>
        {session.youtube_channel && <p>{session.youtube_channel.title} <code>{session.youtube_channel.channel_id}</code></p>}
        </div>
        {session.youtube_channel ? <>
          <button className="outline" disabled={busy} onClick={disconnectYouTube}>Disconnect</button>
        </> : <button disabled={busy} onClick={connectYouTube}>Connect YouTube</button>}
      </section>}
      <div className="layout"><div>
        <section id="upload-video"><h2>Upload video</h2><p>MP4 · up to {Math.round(maxBytes / 1_000_000)} MB · up to {maxMinutes} minutes · {maxHeight}p</p>
          <form onSubmit={upload}><label>Source video<input type="file" name="source" accept=".mp4,video/mp4" required disabled={busy || !!active} /></label>
            {session.mode === "local-media" && <label>Spoken language
              <select name="speech-language" defaultValue="auto" disabled={busy || !!active}>
                <option value="auto">Auto detect / mixed</option><option value="en">English</option><option value="te">Telugu</option>
              </select>
            </label>}
            <button disabled={busy || !!active}>Upload and queue</button>
            {progress !== null && <progress aria-label="Source transfer" max="100" value={progress} />}
          </form>
        </section>
        {current && <section>
          <h2>Job status</h2><p className="status" role="status">{label(current.status)}</p>
          {current.error && <p>{current.error}</p>}
          {current.video_id && (current.video_id.startsWith("mock-") ?
            <p>Simulated video ID <code>{current.video_id}</code></p> :
            <p><a href={"https://studio.youtube.com/video/" + encodeURIComponent(current.video_id) + "/edit"}
              target="_blank" rel="noreferrer">Open private video in YouTube Studio</a></p>)}
          {current.status === "FAILED_PERMANENT" && current.error !== null &&
            (current.error.includes("YouTube") || current.error.includes("Studio")) &&
            <button className="outline" disabled={busy} onClick={allowRetry}>I checked Studio, allow a retry</button>}
          {["UPLOADING", "QUEUED", "AWAITING_APPROVAL", "APPROVED"].includes(current.status) &&
            <button className="outline" disabled={busy} onClick={() => void action(async () => {
              await api("/jobs/" + current.id + "/cancel", "POST");
              setJobs(await api<Job[]>("/jobs"));
            })}>Cancel job</button>}
          {detail?.id === current.id && <ol>{detail.events.map((entry, i) =>
            <li key={i}>{label(entry.status)} <small>{new Date(entry.at * 1000).toLocaleTimeString()}</small></li>)}</ol>}
        </section>}
        {draft && current && <section><h2>{draft.live_eligible ? "Review private YouTube upload" : "Review private mock upload"}</h2>
          <img className="preview" src={"/api/jobs/" + current.id + "/preview/thumbnail.jpg"} alt="Generated thumbnail" />
          {session.mode === "local-media" && <video controls preload="metadata" className="preview"
            src={"/api/jobs/" + current.id + "/preview/original.mp4"} aria-label="Source video preview">
            {!draft.caption_issue && <>
              <track key={"en-" + captionVersion} kind="subtitles" label="English" srcLang="en"
                src={"/api/jobs/" + current.id + "/preview/en.vtt?v=" + captionVersion} />
              <track key={"te-" + captionVersion} kind="subtitles" label="Telugu" srcLang="te"
                src={"/api/jobs/" + current.id + "/preview/te.vtt?v=" + captionVersion} />
            </>}
          </video>}
          {draft.caption_issue ? <p role="status">{draft.caption_issue} You can supply both SRT tracks manually.</p> :
            <p><a href={"/api/jobs/" + current.id + "/preview/te.srt"} lang="te">తెలుగు</a> · <a href={"/api/jobs/" + current.id + "/preview/en.srt"}>English captions</a></p>}
          {draft.can_retry_telugu && <button className="outline" disabled={busy} onClick={() => void action(async () => {
            const queued = await api<Job>("/jobs/" + current.id + "/retry-telugu", "POST");
            setJobs(previous => previous.map(job => job.id === queued.id ? queued : job));
          })}>Retry with Telugu</button>}
          {captionEditor ? <form onSubmit={saveCaptions}>
            <label>English SRT<textarea required rows={5} value={captions.en}
              onChange={event => setCaptions({ ...captions, en: event.target.value })} /></label>
            <label>Telugu SRT<textarea required rows={5} value={captions.te}
              onChange={event => setCaptions({ ...captions, te: event.target.value })} /></label>
            <button disabled={busy}>Validate and save captions</button>
          </form> : <button className="outline" disabled={busy} onClick={editCaptions}>
            {draft.caption_issue ? "Add captions" : "Edit captions"}
          </button>}
          <p>{draft.chapters_reason}</p>
          <form onSubmit={approve}>
            <label>Title<input name="title" defaultValue={draft.title} maxLength={100} required /></label>
            <label>Description<textarea name="description" defaultValue={draft.description} rows={3} /></label>
            {Object.entries({ kids: "Made for kids", altered: "Altered or synthetic content", notify: "Notify subscribers" }).map(([key, text]) =>
              <label key={key}>{text}<select name={key} required defaultValue=""><option value="">Choose</option><option value="yes">Yes</option><option value="no">No</option></select></label>)}
            <label>License<select name="license" required defaultValue=""><option value="">Choose</option><option value="youtube">Standard YouTube</option><option value="creativeCommon">Creative Commons</option></select></label>
            {draft.live_eligible ? (
              <>
                <button value="live" disabled={busy || !!draft.caption_issue || captionEditor}>
                  Upload privately to YouTube
                </button>
                <button value="simulate" className="outline" disabled={busy || !!draft.caption_issue || captionEditor}>
                  Simulate only
                </button>
              </>
            ) : (
              <button disabled={busy || !!draft.caption_issue || captionEditor}>Approve simulation</button>
            )}
          </form>
        </section>}
      </div><aside><section><h2>Job history</h2>{jobs.length === 0 ? <p>No jobs yet.</p> :
        <ul>{jobs.map(job => <li key={job.id}><button className="history" aria-pressed={current?.id === job.id} onClick={() => setSelected(job.id)}>
          <span>{label(job.status)}</span><small>{new Date(job.created * 1000).toLocaleString()}</small></button></li>)}</ul>}</section></aside></div>
    </>}
  </main>;
}

function WorkspaceIllustration() {
  return <div className="workspace-art" aria-hidden="true">
    <div className="art-grid" />
    <div className="art-frame">
      <div className="art-screen"><span className="art-play" /></div>
      <div className="art-timeline"><i /><i /><i /></div>
    </div>
    <div className="art-captions"><span>CC</span><i /><i /></div>
  </div>;
}

createRoot(document.getElementById("root")!).render(<App />);
