/** Delete one record from its own page (DbForm; the toolbar has already asked twice). The server decides: its
 *  refusal is told whole and the record stays. True when it is gone. */
import { deleteRecord } from '@/api/wcapi';
import { refusalMessage } from '@/hooks/useRecordForm';

type Tell = (toast: { message: string; type: 'success' | 'error'; duration?: number }) => void;

export async function deleteFromPage(modelName: string, id: number, label: string, tell: Tell): Promise<boolean> {
  try {
    await deleteRecord(modelName, id);
  } catch (err) {
    tell({ message: `${label} was not deleted: ${refusalMessage(err)}`, type: 'error', duration: 10000 });
    return false;
  }
  tell({ message: `${label} deleted`, type: 'success' });
  return true;
}
