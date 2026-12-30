/** Add: the server makes the record (`new`) and hands it back, and its page opens. The dashboard's
 *  "+ Order" buttons and the Add on a record's own toolbar both do this. */
import { useCallback } from 'react';
import { useDispatch } from 'react-redux';
import { newRecord, refusedFrom } from '@/api/wcapi';
import { useWindowManager } from '@/context/WindowManagerContext';
import { showToast } from '@/store/slices/toastSlice';

export function useAddRecord(): (model: string) => Promise<void> {
  const dispatch = useDispatch();
  const { ensureWindow } = useWindowManager();
  return useCallback(async (model: string) => {
    try {
      const made = await newRecord(model);
      // Made, and not theirs to open until it is published: said, and no page that would read "not found".
      if (made.not_published) { dispatch(showToast({ message: made.not_published, type: 'info' })); return; }
      ensureWindow(`/${model}/${made.id}`, `${model} #${made.id}`);
    } catch (err) {
      dispatch(showToast({ message: `No ${model} was made: ${refusedFrom(err).message}`, type: 'error' }));
    }
  }, [dispatch, ensureWindow]);
}
