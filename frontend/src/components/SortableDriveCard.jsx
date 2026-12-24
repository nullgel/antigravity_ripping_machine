import React from 'react';
import { useSortable } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { GripVertical } from 'lucide-react';
import DriveCard from './DriveCard';

export default function SortableDriveCard({ isReorderMode = false, ...cardProps }) {
  const { drive } = cardProps;
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    id: drive.device_path,
    disabled: !isReorderMode,
  });

  if (!isReorderMode) {
    return <DriveCard {...cardProps} />;
  }

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  return (
    <div
      ref={setNodeRef}
      style={style}
      {...attributes}
      {...listeners}
      className={`relative rounded-xl select-none touch-none cursor-grab active:cursor-grabbing ring-1 ring-dashed ring-slate-600/80 hover:ring-slate-400/90 transition-opacity ${
        isDragging ? 'opacity-35 z-10' : ''
      }`}
      title="Drag to reorder this drive card"
    >
      <div className="pointer-events-none absolute -top-2.5 left-1/2 -translate-x-1/2 z-20 inline-flex items-center space-x-1 px-2 py-0.5 rounded-full bg-slate-800 border border-slate-600/90 text-[10px] font-medium text-slate-200 shadow-md">
        <GripVertical className="w-3 h-3 text-slate-400" />
        <span>Drag</span>
      </div>
      <div className="pointer-events-none">
        <DriveCard {...cardProps} />
      </div>
    </div>
  );
}
