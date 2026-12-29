/**
 * AutomaticEmail — the company's switches for the emails documents send by themselves (Bill, 2026-12-20),
 * and for an invoice's own (Q835), which needs both on. Stored in the company profile, config.email.automatic
 * and config.email.automatic_invoice; what each is when the company has never chosen is the server's answer
 * (GET /wcapi/me/ automatic_email, automatic_invoice_email), said in one place there.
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
  const [on, setOn] = useState<{ automatic: boolean; automatic_invoice: boolean } | null>(null);
  const read = useCallback(() => apiClient.get("/wcapi/me/")
    .then((res) => setOn({ automatic: res.data.data.automatic_email, automatic_invoice: res.data.data.automatic_invoice_email }))
    .catch((e) => console.error("[automatic email] could not read the switches:", e)), []);
  useEffect(() => { read(); }, [read]);

  const save = async (name: "automatic" | "automatic_invoice", to: boolean) => {
    try {
      await saveRecord("setting", { id: company.settingId, version: company.version, config: { email: { [name]: to } } });
      dispatch(showToast({ message: `Automatic ${name === "automatic" ? "" : "invoice "}email turned ${to ? "on" : "off"}`, type: "success" }));
    } catch (err) {
      dispatch(showToast({ message: `Not saved: ${refusalMessage(err)}`, type: "error" }));
    }
    await read();
    onSaved();
  };

  if (on === null) return null;
  const invoices = on.automatic && on.automatic_invoice;
  return (
    <div className="automatic-email" data-wc="automatic-email">
      {mayEdit ? (
        <>
          <label>
            <input type="checkbox" checked={on.automatic} onChange={(e) => save("automatic", e.target.checked)} />
            Send document emails automatically
          </label>
          <label>
            <input type="checkbox" checked={invoices} disabled={!on.automatic}
              onChange={(e) => save("automatic_invoice", e.target.checked)} />
            Send invoices automatically too
          </label>
        </>
      ) : (
        <>
          <span>Document emails are sent automatically: {on.automatic ? "yes" : "no"}</span>
          <span>Invoices are sent automatically: {invoices ? "yes" : "no"}</span>
        </>
      )}
      <p>
        To the customer: a quote when it is released, an order when it is made, a payment when it is received. An
        invoice is emailed when it is released or posted only if its own switch is on too: posting many old invoices
        with it on emails every one of their customers. When an email is off, whoever saves the document is told and
        can send it then. The switches never stop a password link, an invitation or a letter, which a person asks for.
      </p>
    </div>
  );
}
