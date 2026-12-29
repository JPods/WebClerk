/**
 * AutomaticEmail — the company's switches for the emails documents send by themselves, one for each kind of
 * document (Bill, Q835). Stored in the company profile, config.email.automatic.<model>; which there are, and what
 * each is when the company has never chosen, is the server's answer (GET /wcapi/me/ automatic_email).
 */
import { useCallback, useEffect, useState } from "react";
import { useDispatch } from "react-redux";
import apiClient from "@/api/axios";
import { saveRecord } from "@/api/wcapi";
import { refusalMessage } from "@/hooks/useRecordForm";
import { showToast } from "@/store/slices/toastSlice";
import "./AutomaticEmail.css";

/** When each kind goes to the document's contact. */
const WHEN: Record<string, string> = {
  invoice: "when it is released or posted",
  order: "when it is made",
  quote: "when it is released",
  cash: "when a payment is received",
};

export default function AutomaticEmail({ company, mayEdit, onSaved }: {
  company: { settingId: number; version: number }; mayEdit: boolean; onSaved: () => void;
}) {
  const dispatch = useDispatch();
  const [on, setOn] = useState<Record<string, boolean> | null>(null);
  const read = useCallback(() => apiClient.get("/wcapi/me/")
    .then((res) => setOn(res.data.data.automatic_email))
    .catch((e) => console.error("[automatic email] could not read the switches:", e)), []);
  useEffect(() => { read(); }, [read]);

  const save = async (model: string, to: boolean) => {
    try {
      await saveRecord("setting", { id: company.settingId, version: company.version, config: { email: { automatic: { [model]: to } } } });
      dispatch(showToast({ message: `Automatic ${model} email turned ${to ? "on" : "off"}`, type: "success" }));
    } catch (err) {
      dispatch(showToast({ message: `Not saved: ${refusalMessage(err)}`, type: "error" }));
    }
    await read();
    onSaved();
  };

  if (on === null) return null;
  return (
    <div className="automatic-email" data-wc="automatic-email">
      <strong>Emails sent automatically</strong>
      {Object.entries(on).map(([model, sends]) => (mayEdit ? (
        <label key={model}>
          <input type="checkbox" checked={sends} onChange={(e) => save(model, e.target.checked)} />
          {model}, {WHEN[model]}
        </label>
      ) : <div key={model}>{model}, {WHEN[model]}: {sends ? "yes" : "no"}</div>))}
      <p>
        Each goes to the document's contact. Posting many old invoices with the invoice email on emails every one of
        their customers. When an email is off, nothing is sent and nobody is told; an invoice, order or quote can still be
        emailed from its Email report. These never stop a password link, an invitation or a letter, which a person asks for.
      </p>
    </div>
  );
}
