import moment from "moment-timezone";
import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { url, valid_url } from "../utils/urls";
import { choiceLabel } from "../utils/choices";
import { formatNumber, isNumericField } from "../utils/numbers";
import { Icon } from "./ui";
import HtmlFrame from "./HtmlFrame";

// Values longer than this can't fit on one line in a detail cell, so they get
// the wrap + expand treatment instead of being ellipsised.
const WRAP_THRESHOLD = 60;

function ShowMoreToggle({ expanded, onToggle }) {
    return (
        <button type="button" className="text-xs text-fg-3 hover:cursor-pointer" onClick={onToggle}>
            Show {expanded ? "less" : "more"}
        </button>
    );
}

export default function ReadOnlyField({ value, metadata, link = true, expandable = false }) {
    const textRef = useRef(null);
    const [textExpanded, setTextExpanded] = useState(false);
    const [textOverflows, setTextOverflows] = useState(false);

    // Only measure while clamped — an expanded element never overflows, and
    // clearing the flag there would hide the "Show less" toggle.
    useLayoutEffect(() => {
        const el = textRef.current;
        if (el && !textExpanded) {
            setTextOverflows(el.scrollHeight > el.clientHeight + 1);
        }
    }, [value, textExpanded]);

    if (metadata === undefined) {
        return <>[undefined]</>;
    }

    const isAIField = metadata.type?.startsWith("AI");

    // Choices render as short labels through the same fallback, so they never
    // need wrapping.
    const isLongText = expandable
        && typeof value === "string"
        && !metadata.choices
        && (value.includes("\n") || value.length > WRAP_THRESHOLD);

    const content = <>
        {metadata.type === "JSONField" || metadata.type === "AITagsField" ? (
            <span>{JSON.stringify(value)}</span>
        ) : value && metadata.type === "IconField" ? (
            <span className="inline-flex items-center gap-2">
                <Icon name={value} size={14} color="currentColor" />
                {choiceLabel(metadata, value)}
            </span>
        ) : value && metadata.type === "ImageField" ? (
            <img src={value} className="h-5 w-5 rounded-full" width={50} height={50} alt="" />
        ) : value && metadata.type === "DateTimeField" ? (
            <span>{moment(value).tz("Europe/Copenhagen").format("lll")}</span>
        ) : value && metadata.type === "DateField" ? (
            <span>{moment(value).tz("Europe/Copenhagen").format("ll")}</span>
        ) : value && (metadata.type === "ForeignKey" || metadata.type === "OneToOneField" || metadata.type === "AIForeignKeyField") ? (
            // A record the person may not view comes as only its ID: shown, not linked.
            !value.label ? <span>{value.id}</span> : link && valid_url(value.id) ? (
                <span className="flex flex-row items-center gap-1">
                    {value.object_images && value.object_images.length > 0 && (
                        <img src={value.object_images[0]} width={50} height={50} className="h-5 w-5 rounded-full" alt="" />
                    )}
                    <Link to={url(value.id)} className="ck-fk-link font-medium">{value.label}</Link>
                </span>
            ) : <span>{value.label}</span>
        ) : value && (metadata.type === "WYSIWYGEditorField" || metadata.type === "EmailWYSIWYGEditorField") ? (
            <HtmlFrame html={value} />
        ) : value && (metadata.type === "BooleanField" || metadata.type === "AIBooleanField") ? (
            <span>{value ? "Yes" : "No"}</span>
        ) : value && metadata.type === "MoneyField" ? (
            <span>
                {typeof value === 'object' && value !== null && 'amount' in value
                    ? (value.currency === value.default_currency || value.amount_default_currency == null
                        ? `${formatNumber(value.amount)} ${value.currency}`
                        : `${formatNumber(value.amount)} ${value.currency} (${formatNumber(value.amount_default_currency)} ${value.default_currency})`)
                    : value}
            </span>
        ) : value && metadata.type === "PhoneNumberField" ? (
            <a href={`tel:${value}`} className="ck-fk-link">{value}</a>
        ) : value && metadata.type === "FileField" ? (
            <a href={value} target="_blank" rel="noopener noreferrer" className="ck-fk-link font-medium">{value}</a>
        ) : value && metadata.type === "CrudKitPositiveIntegerField" && typeof value === 'string' && link && valid_url(value) ? (
            <Link to={url(value)} className="ck-fk-link font-medium">{value}</Link>
        ) : isNumericField(metadata) && value != null && value !== "" ? (
            <span>{formatNumber(value)}</span>
        ) : isLongText ? (
            <span className="ck-ro-text">
                <span ref={textRef} className={`ck-ro-text-body${textExpanded ? "" : " is-clamped"}`}>{value}</span>
                {textOverflows && (
                    <ShowMoreToggle expanded={textExpanded} onToggle={() => setTextExpanded(!textExpanded)} />
                )}
            </span>
        ) : (
            <span>{choiceLabel(metadata, value)}</span>
        )}
    </>;

    if (isAIField && value) {
        return (
            <span className="flex flex-row items-center gap-1">
                <Icon name="sparkles" size={14} color="var(--primary-400)" />
                {content}
            </span>
        );
    }

    return content;
}
