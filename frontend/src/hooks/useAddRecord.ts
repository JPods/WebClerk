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
      const { id } = await newRecord(model);
      ensureWindow(`/${model}/${id}`, `${model} #${id}`);
    } catch (err) {
      dispatch(showToast({ message: `No ${model} was made: ${refusedFrom(err).message}`, type: 'error' }));
    }
  }, [dispatch, ensureWindow]);
}
