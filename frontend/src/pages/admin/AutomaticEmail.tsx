/**
 * AutomaticEmail — the company's switch for the emails documents send by themselves (Bill, 2026-12-20).
 * Stored in the company profile, config.email.automatic; whether it is on when the company has never
 * chosen is the server's answer (GET /wcapi/me/ automatic_email), said in one place there.
 */
import { useCallback, useEffect, useState } from "react";
import { useDispatch } from "react-redux";
import apiClient from "@/api/axios";
import { saveRecord } from "@/api/wcapi";
import { refusalMessage } from "@/hooks/useRecordForm";
import { showToast } from "@/store/slices/toastSlice";
import "./AutomaticEmail.css";

export default function AutomaticEmail({ company, mayEdit, onSaved }: {
  company: { settingId: number; version: number }; mayEdit: boolean; onSaved: () => void;
}) {
  const dispatch = useDispatch();
  const [on, setOn] = useState<boolean | null>(null);
  const read = useCallback(() => apiClient.get("/wcapi/me/")
    .then((res) => setOn(res.data.data.automatic_email))
    .catch((e) => console.error("[automatic email] could not read the switch:", e)), []);
  useEffect(() => { read(); }, [read]);

  const save = async (automatic: boolean) => {
    try {
      await saveRecord("setting", { id: company.settingId, version: company.version, config: { email: { automatic } } });
      dispatch(showToast({ message: `Automatic email turned ${automatic ? "on" : "off"}`, type: "success" }));
    } catch (err) {
      dispatch(showToast({ message: `Not saved: ${refusalMessage(err)}`, type: "error" }));
    }
    await read();
    onSaved();
  };

  if (on === null) return null;
  return (
    <div className="automatic-email" data-wc="automatic-email">
      {mayEdit ? (
        <label>
          <input type="checkbox" checked={on} onChange={(e) => save(e.target.checked)} />
          Send document emails automatically
        </label>
      ) : <span>Document emails are sent automatically: {on ? "yes" : "no"}</span>}
      <p>
        To the customer: a quote or an invoice when it is released, an order when it is made, a payment when it is
        received. When this is off, whoever saves the document is told and can send the email then. It never stops a
        password link, an invitation or a letter, which a person asks for.
      </p>
    </div>
  );
}
