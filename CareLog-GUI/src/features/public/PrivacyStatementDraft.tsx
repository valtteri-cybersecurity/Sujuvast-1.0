import { DRAFT_TEXT, privacySections } from './privacyStatementDraft';

/**
 * The draft of the privacy statement: the overview, the statement with its contents and every
 * section as plain readable text, without cards that open. Shown only in development until the
 * GUI-PUBLIC-03B gate.
 */
export function PrivacyStatementDraft() {
  const contents = [];
  const sections = [];
  for (const section of privacySections) {
    contents.push(
      <li key={section.id}>
        <a href={`#${section.id}`}>{section.title}</a>
      </li>,
    );
    const paragraphs = [];
    if (section.paragraphs.length === 0) {
      paragraphs.push(
        <p key="draft" className="privacy-section__draft">
          {DRAFT_TEXT}
        </p>,
      );
    }
    for (const paragraph of section.paragraphs) {
      paragraphs.push(<p key={paragraph}>{paragraph}</p>);
    }
    sections.push(
      <section key={section.id} id={section.id} className="privacy-section" aria-labelledby={`${section.id}-title`}>
        <h3 id={`${section.id}-title`} className="privacy-section__title">
          {section.title}
        </h3>
        {paragraphs}
      </section>,
    );
  }

  return (
    <>
      <section className="privacy-block" aria-labelledby="privacy-overview-title">
        <h2 id="privacy-overview-title" className="privacy-block__title">
          Tietosuojan yleiskuva
        </h2>
        <p className="privacy-section__draft">{DRAFT_TEXT}</p>
      </section>

      <section className="privacy-block" aria-labelledby="privacy-statement-title">
        <h2 id="privacy-statement-title" className="privacy-block__title">
          Tietosuojaseloste
        </h2>
        <p className="privacy-draft-notice" role="note">
          Luonnos. Seloste täydennetään ja tarkistetaan ennen julkaisua.
        </p>
        <nav className="privacy-contents" aria-labelledby="privacy-contents-title">
          <h3 id="privacy-contents-title" className="privacy-section__title">
            Sisällysluettelo
          </h3>
          <ol>{contents}</ol>
        </nav>
        {sections}
      </section>
    </>
  );
}
