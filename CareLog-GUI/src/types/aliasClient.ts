/** A client of the alias profile: the only customer data of Sujuvast 1.0. */
export interface AliasClientRecord {
  id: number;
  /** Kutsumanimi. Personal data: never logged and never part of an address. */
  nickname: string;
  archived: boolean;
}
