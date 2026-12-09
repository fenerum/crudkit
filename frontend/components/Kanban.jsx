import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {
    DndContext,
    DragOverlay,
    KeyboardSensor,
    PointerSensor,
    closestCorners,
    pointerWithin,
    useSensor,
    useSensors,
} from '@dnd-kit/core';
import {
    arrayMove,
    sortableKeyboardCoordinates,
} from '@dnd-kit/sortable';
import KanbanColumn from "./KanbanColumn";
import InlineCreateModal from "./InlineCreateModal";
import {groupBy} from "../utils/groupby";
import CrudKitAPIClient from "../data/api";
import { toast } from "react-toastify";
import ErrorMessage from "./ErrorMessage.jsx";
import { Icon } from "./ui";
import { formatApiError } from "../utils/apiErrors";

// Columns stretch to the tallest one, so the pointer can drop a card from
// deep in a long column straight into a short one without scrolling back up.
// Falls back to closestCorners when the pointer is outside every column.
const collisionDetection = (args) => {
    const hits = pointerWithin(args);
    return hits.length ? hits : closestCorners(args);
};

const NUMERIC_FIELD_TYPES = new Set([
    'IntegerField', 'PositiveIntegerField', 'SmallIntegerField', 'PositiveSmallIntegerField',
    'BigIntegerField', 'PositiveBigIntegerField', 'FloatField', 'DecimalField',
]);

export default function KanbanBoard({objectList, view, model, metadata, q = ''}) {
    const client = useMemo(() => new CrudKitAPIClient(), []);

    const groupByField = view?.group_by ? metadata.fields[view.group_by] : null;
    const initialColumns = groupByField?.choices ? groupByField.choices : [];
    // When the view sorts by a numeric field, dropping a card renumbers its
    // column in that field so the order survives a reload.
    const orderBy = view?.order_by?.split(',')[0].trim() || '';
    const orderDescending = orderBy.startsWith('-');
    const orderFieldMeta = metadata.fields[orderBy.replace(/^-/, '')];
    const orderField = NUMERIC_FIELD_TYPES.has(orderFieldMeta?.type) && orderFieldMeta.editable ? orderFieldMeta.name : null;
    const [columns, setColumns] = useState(initialColumns);
    const [objectMap, setObjectMap] = useState({});
    const filterText = q;
    const [draggedItemData, setDraggedItemData] = useState(null);
    const [activeId, setActiveId] = useState();
    // Column whose "+" opened the create modal; the new card starts in it.
    const [addingTo, setAddingTo] = useState(null);
    // handleDragOver moves the card between columns while dragging, so the
    // column it started in has to be remembered to revert a rejected drop.
    const dragSourceRef = useRef(null);
    const isTouchDevice = typeof window !== 'undefined' && window.matchMedia('(pointer: coarse)').matches;
    const sensors = useSensors(
        useSensor(PointerSensor, { activationConstraint: { distance: isTouchDevice ? Infinity : 5 } }),
        useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
    );

    const getGrouper = useCallback(
      (object) => groupByField?.type === "ForeignKey" ? object[view.group_by]?.id : object[view.group_by],
      [groupByField, view.group_by]
    );

    const [items, setItems] = useState(() => {
        if (!groupByField || !objectList) return {};
        const validObjectIds = new Set(objectList.map(obj => obj.id));
        const initial = Object.fromEntries(columns.map(([key]) => [key, []]));
        const grouped = groupBy(objectList, (object) => getGrouper(object), (object) => object.id);
        Object.entries(grouped).forEach(([columnId, itemIds]) => {
            if (initial[columnId]) initial[columnId] = itemIds.filter(id => validObjectIds.has(id));
        });
        return initial;
    });

    useEffect(() => {
        const next = {};
        objectList?.forEach(obj => { next[obj.id] = obj; });
        setObjectMap(next);
    }, [objectList]);

    useEffect(() => {
        if (!groupByField || !objectList || !Array.isArray(objectList)) return;
        const validObjectIds = new Set(objectList.map(obj => obj.id));
        const next = Object.fromEntries(columns.map(([key]) => [key, []]));
        const grouped = groupBy(objectList, (object) => getGrouper(object), (object) => object.id);
        Object.entries(grouped).forEach(([columnId, itemIds]) => {
            if (next[columnId]) next[columnId] = itemIds.filter(id => validObjectIds.has(id));
        });
        setItems(next);
        setActiveId(null);
        setDraggedItemData(null);
    }, [objectList, columns, getGrouper, groupByField]);

    const loadColumns = useCallback(async () => {
        const response = await client.list(metadata.fields[view.group_by].related_model_type);
        const data = response?.isPaginated ? response.results : response;
        return Array.isArray(data) ? data.map((result) => [result.id, result.label]) : [];
    }, [client, metadata.fields, view.group_by]);

    const getFilteredItems = useCallback(() => {
        if (!filterText) return items;
        const filtered = {};
        const ql = filterText.toLowerCase();
        Object.keys(items).forEach(columnId => {
            filtered[columnId] = items[columnId].filter(itemId => {
                const obj = objectMap[itemId];
                if (!obj) return false;
                return view.fields.some(field => {
                    const value = obj[field];
                    if (value === null || value === undefined) return false;
                    if (typeof value === 'object' && value.label) return value.label.toLowerCase().includes(ql);
                    return String(value).toLowerCase().includes(ql);
                });
            });
        });
        return filtered;
    }, [items, filterText, objectMap, view.fields]);

    useEffect(() => {
        if (!groupByField) return;
        (async () => {
            if (groupByField.type === "ForeignKey" && columns.length === 0) {
                const data = await loadColumns();
                setColumns(data);
                setItems(
                    Object.assign(
                        Object.fromEntries(data.map(([key]) => [key, []])),
                        groupBy(objectList || [], (object) => object[view.group_by]?.id, (object) => object.id),
                    )
                );
            }
        })();
    }, [columns.length, groupByField, loadColumns, objectList, view.group_by]);

    const addPrefill = useMemo(() => {
        if (addingTo === null) return null;
        const label = columns.find(([id]) => id === addingTo)?.[1];
        const value = groupByField?.type === "ForeignKey" ? { id: addingTo, label: label || String(addingTo) } : addingTo;
        return { [view.group_by]: value };
    }, [addingTo, columns, groupByField, view.group_by]);

    const isDataLimited = objectList?.length >= 500;

    if (!view.group_by) {
        return <ErrorMessage message="Error: Kanban view requires a group_by field to be configured." />;
    }
    if (!groupByField) {
        return <ErrorMessage message={`Error: The group_by field '${view.group_by}' does not exist in the model metadata.`} />;
    }
    if (!Array.isArray(objectList)) {
        console.error('objectList is not an array:', objectList);
        return <ErrorMessage message="Error: Invalid data format received." />;
    }

    return (
        <div className="flex flex-col gap-2">
            {isDataLimited && (
                <div className="flex items-start gap-2.5 rounded-md border border-border-1 bg-bg-2 px-3 py-2.5">
                    <span className="text-warn flex-shrink-0 mt-0.5">
                        <Icon name="alert-triangle" size={14} color="currentColor" />
                    </span>
                    <p className="text-xs text-fg-2 leading-snug">
                        Showing the first 500 items. There may be more data not displayed — add a filter to narrow results.
                    </p>
                </div>
            )}

            {/* Board */}
            <div className="overflow-x-auto pb-2 -mx-1.5 px-1.5">
                <DndContext
                    sensors={sensors}
                    collisionDetection={collisionDetection}
                    onDragStart={handleDragStart}
                    onDragOver={handleDragOver}
                    onDragEnd={handleDragEnd}
                >
                    <div className="flex gap-2.5 items-stretch">
                        {columns.map(([id, label], index) => (
                            <KanbanColumn
                                key={id}
                                id={id}
                                label={label}
                                index={index}
                                items={getFilteredItems()[id] || []}
                                objectList={objectList}
                                objectMap={objectMap}
                                showColumnCount={true}
                                view={view}
                                metadata={metadata}
                                onAdd={() => setAddingTo(id)}
                            />
                        ))}
                    </div>

                    {/* The drop animation scrolls the card's new spot into view
                        first, yanking a long board back to the top. */}
                    <DragOverlay dropAnimation={null}>
                        {activeId && draggedItemData && (
                            <div className="ck-deal-card" style={{width: 280, opacity: 0.85}}>
                                <p className="text-sm font-medium text-fg-1 truncate">
                                    {draggedItemData?.label || draggedItemData?.id || 'Item'}
                                </p>
                            </div>
                        )}
                    </DragOverlay>
                </DndContext>
            </div>

            {addingTo !== null && (
                <InlineCreateModal
                    type={model}
                    prefill={addPrefill}
                    onCreated={() => setAddingTo(null)}
                    onClose={() => setAddingTo(null)}
                />
            )}
        </div>
    );

    function findContainer(id) {
        if (id in items) return id;
        return Object.keys(items).find((key) => items[key].includes(id));
    }

    function handleDragStart(event) {
        const { active } = event;
        const { id } = active;
        if (!objectMap[id]) return;
        dragSourceRef.current = findContainer(id);
        setActiveId(id);
        setDraggedItemData(objectMap[id]);
    }

    function handleDragOver(event) {
        const { active, over } = event;
        if (!over) return;
        const { id } = active;
        const { id: overId } = over;
        const activeContainer = findContainer(id);
        const overContainer = findContainer(overId);
        if (!activeContainer || !overContainer || activeContainer === overContainer) return;

        setItems((prev) => {
            const activeItems = prev[activeContainer];
            const overItems = prev[overContainer];
            const activeIndex = activeItems.indexOf(id);
            const overIndex = overItems.indexOf(overId);
            let newIndex;
            if (overId in prev) {
                newIndex = overItems.length + 1;
            } else {
                const isBelowLastItem = over && overIndex === overItems.length - 1;
                const modifier = isBelowLastItem ? 1 : 0;
                newIndex = overIndex >= 0 ? overIndex + modifier : overItems.length + 1;
            }
            return {
                ...prev,
                [activeContainer]: prev[activeContainer].filter((item) => item !== active.id),
                [overContainer]: [
                    ...prev[overContainer].slice(0, newIndex),
                    items[activeContainer][activeIndex],
                    ...prev[overContainer].slice(newIndex, prev[overContainer].length)
                ]
            };
        });
    }

    function handleDragEnd(event) {
        const { active, over } = event;
        const sourceContainer = dragSourceRef.current;
        dragSourceRef.current = null;
        setActiveId(null);
        setDraggedItemData(null);
        if (!over) return;
        const { id } = active;
        const { id: overId } = over;
        if (!objectMap[id]) return;
        const activeContainer = findContainer(id);
        const overContainer = findContainer(overId);
        if (!activeContainer || !overContainer || !sourceContainer) return;
        const activeIndex = items[activeContainer].indexOf(id);
        const overIndex = items[overContainer].indexOf(overId);
        const sameColumn = sourceContainer === overContainer;
        const moved = activeContainer === overContainer && activeIndex !== overIndex;

        // Without an order field a reorder within a column can't be saved,
        // so the card snaps back rather than pretending.
        let columnIds = items[overContainer];
        if (moved && (orderField || !sameColumn)) {
            columnIds = arrayMove(columnIds, activeIndex, overIndex);
            setItems((prev) => ({...prev, [overContainer]: columnIds}));
        }
        const persistOrder = () => {
            if (!orderField) return;
            client.reorder(model, orderField, orderDescending ? [...columnIds].reverse() : columnIds)
                .catch(error => {
                    toast.error(formatApiError(error, metadata.fields) || 'Failed to save the order');
                    console.error('Error saving card order:', error);
                });
        };
        if (sameColumn) {
            if (moved) persistOrder();
            return;
        }

        client.partialUpdate(model, id, {
            [view.group_by]: overContainer,
        })
        .then(() => {
            toast.success('Status updated');
            const updatedObj = {...objectMap[id]};
            if (groupByField.type === "ForeignKey") {
                const columnLabel = columns.find(col => col[0] === overContainer)?.[1];
                updatedObj[view.group_by] = { id: overContainer, label: columnLabel || overContainer };
            } else {
                updatedObj[view.group_by] = overContainer;
            }
            setObjectMap(prev => ({ ...prev, [id]: updatedObj }));
            persistOrder();
        })
        .catch(error => {
            toast.error(formatApiError(error, metadata.fields) || 'Failed to update status');
            console.error('Error updating item status:', error);
            setItems(prev => ({
                ...prev,
                [overContainer]: prev[overContainer].filter(item => item !== id),
                [sourceContainer]: [...prev[sourceContainer], id],
            }));
        });
    }
}
