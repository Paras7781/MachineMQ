import React from "react";
import { AlertTriangle, Loader2, Trash2 } from "lucide-react";
import { Modal } from "./Modal";

export interface DeleteConfirmModalProps {
  open: boolean;
  onClose: () => void;
  onConfirm: () => void;
  entityType: string;
  entityLabel: string;
  consequences?: string;
  errorMessage?: string | null;
  isPending?: boolean;
  disabled?: boolean;
}

export function DeleteConfirmModal({
  open,
  onClose,
  onConfirm,
  entityType,
  entityLabel,
  consequences,
  errorMessage,
  isPending = false,
  disabled = false,
}: DeleteConfirmModalProps) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`Delete ${entityType}`}
      subtitle={`Target: ${entityLabel}`}
      maxWidthClass="max-w-md"
    >
      <div className="space-y-3 text-xs">
        <div className="flex items-start gap-2.5 rounded border border-red-200 bg-red-50 p-3 text-red-900 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red-600 dark:text-red-400" />
          <div>
            <div className="font-semibold">
              Confirm deletion of <span className="font-mono">{entityLabel}</span>?
            </div>
            <p className="mt-1 leading-relaxed text-red-800 dark:text-red-300">
              {consequences ||
                "Unused records are permanently removed. Records with historical machining activity are safely archived so completed hours and audit history remain intact."}
            </p>
          </div>
        </div>

        {errorMessage && (
          <div className="rounded border border-red-400 bg-red-100 p-2.5 font-medium text-red-900 dark:border-red-700 dark:bg-red-950/60 dark:text-red-200">
            {errorMessage}
          </div>
        )}

        <div className="flex flex-wrap justify-end gap-2 pt-1">
          <button
            type="button"
            disabled={isPending}
            onClick={onClose}
            className="rounded border border-slate-300 px-3.5 py-1.5 font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={isPending || disabled}
            onClick={onConfirm}
            className="inline-flex items-center gap-1.5 rounded bg-red-600 px-3.5 py-1.5 font-semibold text-white hover:bg-red-700 disabled:opacity-50"
          >
            {isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
            {isPending ? "Deleting..." : "Confirm Delete"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
