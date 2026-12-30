/**
 * AgentSignOff — the company's switch for whether an agent login may sign off a checklist or a record.
 * Stored in the company profile, config.sign_off.agents; off until the company turns it on. The server
 * changes it for the owner and an admin only (POST /wcapi/setting/<id>/agent_sign_off/).
 */
import { useDispatch } from "react-redux";
import apiClient from "@/api/axios";
import { recordPath } from "@/api/wcapi";
import { refusalMessage } from "@/hooks/useRecordForm";
import { showToast } from "@/store/slices/toastSlice";
import "./AutomaticEmail.css";

export default function AgentSignOff({ company, mayEdit, onSaved }: {
  company: { settingId: number; agentsSign: boolean }; mayEdit: boolean; onSaved: () => void;
}) {
  const dispatch = useDispatch();
  const save = async (on: boolean) => {
    try {
      await apiClient.post(`${recordPath("setting", company.settingId)}agent_sign_off/`, { on });
      dispatch(showToast({ message: `Sign-off by agents turned ${on ? "on" : "off"}`, type: "success" }));
    } catch (err) {
      dispatch(showToast({ message: `Not saved: ${refusalMessage(err)}`, type: "error" }));
    }
    onSaved();
  };
  return (
    <div className="automatic-email" data-wc="agent-sign-off">
      {mayEdit ? (
        <label>
          <input type="checkbox" checked={company.agentsSign} onChange={(e) => save(e.target.checked)} />
          Agents may sign off
        </label>
      ) : <span>Agents may sign off: {company.agentsSign ? "yes" : "no"}</span>}
      <p data-wc="agent-sign-off-who">The owner or an admin changes this.</p>
      <p>
        When this is off, an agent login such as Alice asks a checklist, answers it and comments, and a person signs.
        When it is on, an agent may sign too, and the signoff says that an agent signed and which login.
      </p>
    </div>
  );
}
