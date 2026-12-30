import { useRef, useState } from "react";

type Fields = Record<string, string>;
const labels: Fields = {
  qualification: "Fit · formale und fachliche Anforderungen", requirements: "Belegte Anforderungen",
  paid: "Bezahlt (h/Woche)", actual: "Tatsächlich (h/Woche)", start: "Regulärer Arbeitsbeginn",
  schedule: "Ausschreibung laut Beleg",
  review: "Meine Bewertung", note: "Privater Vermerk",
  prefer: "Bevorzugt (+2)", lower: "Nachrangig (-1)", exclude: "Ausschluss",
  ideal: "Abholung ideal bis (+1 / -1)", latest: "Regulär spätestens (hart)",
  salary: "Wunsch brutto EUR/Monat (+1 / -1)", permanent: "Unbefristet bevorzugen (+1)",
  flexible: "Flexible Zeiten", end: "Reguläres Arbeitsende", travel: "Fahrt zur Abholung (min)",
  pay: "Brutto EUR/Monat", activity: "Belegte Tätigkeit / Einrichtung", view: "Listenfilter",
};
export const decisions: Fields = { open: "Offen", preferred: "Pluspunkte · prüfen", excluded: "Ausgeschlossen" };

export function Preferences({values, id, refresh}: {values: Fields; id: string; refresh: () => Promise<void>}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const profile = id === "profile";
  return <>
    <button type="button" onClick={() => dialog.current?.showModal()}>{profile ? "Profil & Filter" : "Angaben ergänzen"}</button>
    <dialog ref={dialog} style={{background:"#10283b",color:"white",border:"1px solid #517085",borderRadius:12,width:540,maxHeight:"85vh"}}>
      <form autoComplete="off" style={{display:"grid",gap:12}} onSubmit={async e => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        setBusy(true);
        try {
          const response = await fetch("/api/v1/product-v1/profile", {method:"POST",
            headers:{"X-JAP-Action":"profile","Content-Type":"application/json"},
            body:JSON.stringify({key:id, values:data})});
          if (!response.ok) throw Error();
          dialog.current?.close();
          await refresh();
        } catch { setError("Speichern oder Laden fehlgeschlagen. Eingaben und Zeitgrenzen prüfen."); }
        finally { setBusy(false); }
      }}>
        <b>{profile ? "Lokales Profil" : "Eigene Angaben zur Stelle"}</b>
        <small>{profile ? "Kommagetrennte Wortteile in Titel und Tätigkeit. Verneinungen und Kooperationen werden teilweise erkannt. Bitte prüfen. Pluspunkte sind keine Eignungszusage." :
          "Nur belegte Angaben eintragen. Stunden als Dezimalzahl, z. B. 30,5. Fit ist eine Selbsteinschätzung. Einzelne späte Termine zählen nicht als reguläres Ende. Bei erneut bestätigter identischer Stelle bleiben gespeicherte Bewertung und Vermerk erhalten. Übrige Angaben gelten bis zur nächsten Prüfung."}</small>
        {Object.entries(values).map(([key,value]) => {
          const choices = key === "qualification" ? {met:"Erfüllt",partial:"Teilweise erfüllt",missing:"Nicht erfüllt"} :
            key === "schedule" ? {part:"Teilzeit",full:"Vollzeit",optional:"Vollzeit · Teilzeit möglich"} :
            key === "review" ? {interesting:"Interessant",not_relevant:"Nicht relevant",unsure:"Unsicher"} : key === "view" ? decisions : key === "permanent" || key === "flexible" ?
            (profile ? {ja:"Ja (+1)"} : {ja:"Ja",nein:"Nein"}) : null;
          const kind = ["start","end","ideal","latest"].includes(key) ? "time" : ["salary","travel","pay"].includes(key) ? "number" : "text";
          return <label key={key} style={{display:"grid",gridTemplateColumns:"1fr 48%",gap:8}}>
            {labels[key]}
            {choices ? <select name={key} defaultValue={value}>
              <option value="">{key === "view" ? "Alle" : profile ? "Neutral" : "Offen"}</option>
              {Object.entries(choices).map(([v,text]) => <option key={v} value={v}>{text}</option>)}
            </select> : <input type={kind} name={key} defaultValue={value} maxLength={240} min={kind === "number" ? key === "travel" ? 0 : 1 : undefined}/>}
          </label>;
        })}
        {error && <span role="alert">{error}</span>}
        <button disabled={busy}>Lokal speichern</button>
        <button type="button" onClick={e => {e.currentTarget.form?.reset(); dialog.current?.close();}}>Abbrechen</button>
      </form>
    </dialog>
  </>;
}
