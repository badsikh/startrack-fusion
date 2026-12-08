import { useId } from "react";
import { ArrowUpRight, MapPin } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { WelcomeRenderProps } from "../../../../plugins/registry/types";
import lakePhoto from "./qizhen-lake.jpg";
import styles from "./index.module.less";

export default function CampusWelcome({
  greeting,
  description,
  avatar,
  prompts,
  onSubmit,
}: WelcomeRenderProps) {
  const headingId = useId();
  const { t } = useTranslation();

  return (
    <section className={styles.welcome} aria-labelledby={headingId}>
      <div className={styles.cover}>
        <img className={styles.photo} src={lakePhoto} alt="" />
        <div className={styles.intro}>
          {avatar && (
            <div className={styles.avatar}>
              {typeof avatar === "string" ? <img src={avatar} alt="" /> : avatar}
            </div>
          )}
          <h1 id={headingId}>{greeting}</h1>
          {description && <p>{description}</p>}
        </div>
        <a className={styles.credit}
          href="https://www.zju.edu.cn/2018/0917/c32770a1513823/pagem.htm"
          target="_blank" rel="noreferrer">
          <MapPin size={13} aria-hidden="true" />
          {t("chat.campusPhoto", "Zijingang Campus")}
        </a>
      </div>
      {prompts && prompts.length > 0 && (
        <div className={styles.prompts}>
          {prompts.map((prompt, index) => (
            <button
              type="button"
              key={`${index}-${prompt.value}`}
              onClick={() => onSubmit({ query: prompt.value })}
            >
              <span>{prompt.label ?? prompt.value}</span>
              <ArrowUpRight size={17} aria-hidden="true" />
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
