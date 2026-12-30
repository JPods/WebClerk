/** Start an inventory adjustment and open it at its own address, /workorder/<id>, where its form is the adjustment's
 *  (utils/formOfRecord). The side menu's "Inventory Adjustment" and the New workorder page both do this, as Add does
 *  for any record (useAddRecord). */
import { useCallback } from 'react';
import { useDispatch } from 'react-redux';
import { refusedFrom } from '@/api/wcapi';
import { startAdjustment } from '@/api/workorderApi';
import { useWindowManager } from '@/context/WindowManagerContext';
import { showToast } from '@/store/slices/toastSlice';

export function useStartAdjustment(): () => Promise<void> {
  const dispatch = useDispatch();
  const { ensureWindow } = useWindowManager();
  return useCallback(async () => {
    try {
      const id = await startAdjustment();
      ensureWindow(`/workorder/${id}`, `Inventory Adjustment #${id}`);
    } catch (err) {
      dispatch(showToast({ message: `No inventory adjustment was started: ${refusedFrom(err).message}`, type: 'error' }));
    }
  }, [dispatch, ensureWindow]);
}
