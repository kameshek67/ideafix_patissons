import { EmptyState } from "./ui";
import { SuggestButton } from "./SuggestDialog";

/** Вуз есть в справочнике, а льгот по нему в базе нет: честное «нет данных» и просьба помочь. */
export function UniversityNoData({ name }: { name: string }) {
  return (
    <div id="university-no-data" className="space-y-3">
      <EmptyState
        icon="📄"
        title="Пока нет информации о льготах этого вуза"
        text="Помоги нам: оставь ссылку на документ о льготах олимпиадникам — мы проверим и добавим. Это не значит, что льготы нет: мы их просто ещё не собрали."
      />
      <div className="flex justify-center">
        <SuggestButton university={name} label="Оставить ссылку на документ" />
      </div>
    </div>
  );
}
