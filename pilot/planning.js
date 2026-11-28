"use strict";
const crmTemplates=(()=>{
 const scopes={installation:"Lắp đặt",inspection:"Kiểm tra chất lượng",handover:"Bàn giao"};
 const types={materials:"Mua vật tư",travel:"Đi công tác"};
 const choice=(map,key)=>typeof key==="string"&&Object.hasOwn(map,key)?map[key]:null;
 function planningPrompt(input){
  const category=choice(scopes,input?.category);
  return category?"Lập phạm vi công việc xây dựng cho nhóm: "+category+
   ". Chỉ trả về đầu việc, vai trò, phụ thuộc, tiêu chí nghiệm thu và điểm an toàn cần xác nhận. Không giả định dữ liệu dự án.":null;
 }
 function reviewPrompt(input){
  const category=choice(types,input?.category);
  return category?"Tạo checklist rà soát cho loại hồ sơ: "+category+
   ". Liệt kê căn cứ cần đối chiếu, câu hỏi thiếu dữ liệu và điều kiện phải dừng. Không kết luận thay người phê duyệt.":null;
 }
 return {planningPrompt,reviewPrompt};
})();
if(typeof module!=="undefined")module.exports=crmTemplates;
