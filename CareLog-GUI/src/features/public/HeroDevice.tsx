import heroLaptopUrl from '../../assets/decorations/public-hero-laptop.webp';

/**
 * The laptop scene of the hero, cropped from the owner's approved mockup. Every name and figure
 * on its screen is synthetic.
 */
export function HeroDevice() {
  return (
    <div className="hero-device">
      <img
        className="hero-device__image"
        src={heroLaptopUrl}
        width={850}
        height={428}
        alt="Kannettava tietokone, jonka näytöllä on Sujuvastin etusivu esimerkkitiedoin."
        decoding="async"
      />
    </div>
  );
}
